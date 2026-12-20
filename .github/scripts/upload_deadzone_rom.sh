#!/usr/bin/env bash
# ---------------------------------------------------------------------------
# DeadZone GamingPlus - upload and verify the built ROM
#
# Google Drive is the primary destination; PixelDrain is the fallback when
# Drive is unavailable or its quota is exhausted. A build only counts as
# uploaded when the destination was verified (filename, size, hash), and the
# verified result is exported through GITHUB_ENV for the notification step.
#
# Credentials come from the environment (Actions secrets) and are never
# printed. Exits non-zero when neither destination was verified.
#
# Environment:
#   DEADZONE_RCLONE_CONFIG_BASE64  rclone configuration (Drive)
#   PIXELDRAIN_API_KEY            PixelDrain API key
#   DEADZONE_REQUEST_ID           bot request id (optional)
#   DEADZONE_RUNTIME_DIR          checkout of DeadZone-File (build_stage.py)
#   DEADZONE_REPO                 repository being built (notifications)
#   DEADZONE_INPUT_URL            source ROM URL (notifications)
#   DEADZONE_BUILDER_NAME / DEADZONE_BUILDER_ID
# ---------------------------------------------------------------------------
set -Eeuo pipefail

rom_dir=${DEADZONE_ROM_DIR:-toolbuild}
cd "$rom_dir"

# Stage lines go through the ROM's own logger when it is present.
if [[ -f bin/logging.sh ]]; then
    # shellcheck source=/dev/null
    source bin/logging.sh
else
    dz_stage() { printf '[DEADZONE] %s...\n' "$1" >&2; }
fi

filename="$(tr -d '\r\n' < bin/ddevice/output_zip.txt)"
codename="$(tr -d '\r\n' < bin/ddevice/device_f.txt | tr '[:upper:]' '[:lower:]')"
version="$(tr -d '\r\n' < bin/ddevice/base_rom_code.txt)"
[[ "$filename" == "$(basename -- "$filename")" && "$filename" == *.zip && -s "out/$filename" ]] || {
    echo "::error::Missing GamingPlus ZIP"
    exit 1
}
[[ "$codename" =~ ^[a-z0-9_-]+$ ]] || { echo "::error::Invalid device codename"; exit 1; }
if [[ "$version" =~ ^(OS[0-9]+)\. ]]; then
    os_folder="${BASH_REMATCH[1]}"
elif [[ "$version" =~ ^[Vv]([0-9]+)\. ]]; then
    os_folder="MIUI${BASH_REMATCH[1]}"
else
    echo "::error::Cannot derive OS family from ROM version"
    exit 1
fi

size="$(stat -c %s "out/$filename")"
md5="$(md5sum "out/$filename" | awk '{print $1}')"
sha="$(sha256sum "out/$filename" | awk '{print $1}')"
export DEADZONE_RELEASE_CODENAME="$codename" DEADZONE_RELEASE_OS="$os_folder" DEADZONE_RELEASE_ROM_VERSION="$version"
export DEADZONE_RESULT_NAME="$filename" DEADZONE_FILE_SIZE="$size" DEADZONE_INTEGRITY_SHA256="$sha"

tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
umask 077

report_stage() {
    local stage=$1 message=$2
    if [[ -n ${DEADZONE_REQUEST_ID:-} ]]; then
        python3 "$DEADZONE_RUNTIME_DIR/build_stage.py" "$stage" --project gamingplus \
            --request-id "$DEADZONE_REQUEST_ID" --message "$message" || true
    fi
}

# --- Google Drive ----------------------------------------------------------
drive_upload() {
    [[ -n ${DEADZONE_RCLONE_CONFIG_BASE64:-} ]] || { echo "::warning::Drive configuration missing"; return 1; }
    printf '%s' "$DEADZONE_RCLONE_CONFIG_BASE64" | base64 --decode > "$tmp/rclone.conf"
    command -v rclone >/dev/null || { sudo apt-get -qq update && sudo apt-get -qq install -y rclone; }
    local -a rc=(rclone --config "$tmp/rclone.conf" --contimeout 30s --timeout 5m)

    # Google Drive answers transient per-minute quota errors
    # (403 rateLimitExceeded / userRateLimitExceeded) that clear on their own.
    # Retry those with bounded exponential backoff, but not a hard
    # quota/storage exhaustion (quotaExceeded, storageQuotaExceeded, 429):
    # that does not clear, and retrying it burned ~30 minutes of the upload
    # window in production before the PixelDrain fallback ran.
    drive_retry() {
        local attempt=1 max=5 delay=30 out
        drive_quota_exhausted=0
        while :; do
            if out="$("$@" 2>&1)"; then
                printf '%s\n' "$out"
                return 0
            fi
            printf '%s\n' "$out" >&2
            if grep -qiE 'storageQuotaExceeded|quotaExceeded|dailyLimitExceeded|(^|[^0-9])429([^0-9]|$)' <<<"$out"; then
                printf '[Drive] quota exhausted; not retrying (falling back to the next mirror)\n' >&2
                drive_quota_exhausted=1
                return 1
            fi
            if (( attempt >= max )) || ! grep -qiE 'rateLimitExceeded|userRateLimitExceeded|backendError|(^|[^0-9])(500|502|503|504)([^0-9]|$)' <<<"$out"; then
                return 1
            fi
            printf '[Drive] transient error (attempt %d/%d); retrying in %ds\n' "$attempt" "$max" "$delay" >&2
            sleep "$delay"
            attempt=$((attempt + 1))
            delay=$((delay * 2))
        done
    }
    drive_retry "${rc[@]}" lsjson --dirs-only DeadZoneDrive: | jq -e 'any(.[]; .Name == "DeadZone" and .ID == "10JPnmpweh7qDNMYRbijnG-uENb3EhQ4r")' >/dev/null
    local target="DeadZoneDrive:DeadZone/GamingPlus/$codename/$os_folder/$filename"
    report_stage uploading "Uploading GamingPlus ROM to Google Drive"
    echo "[Drive] Uploading $filename"
    drive_retry timeout 3000 "${rc[@]}" copyto --checksum --drive-chunk-size 128M --retries 3 --low-level-retries 5 --stats 30s "out/$filename" "$target" \
        || echo "::warning::Drive transfer returned an error; checking remote"
    local verified=0
    # A quota refusal means the remote will not have the file: skip the
    # verification loop and hand over to the PixelDrain fallback at once.
    if [[ "${drive_quota_exhausted:-0}" == 1 ]]; then
        echo "::warning::Drive quota exhausted; skipping verification and falling back to PixelDrain"
    else
        local attempt
        for attempt in 1 2 3; do
            if timeout 90 "${rc[@]}" lsjson --stat --hash "$target" > "$tmp/info.json" &&
                jq -e --arg name "$filename" --arg md5 "$md5" --argjson size "$size" \
                    '.Name == $name and .Size == $size and (.Hashes.MD5 // .Hashes.md5) == $md5' "$tmp/info.json" >/dev/null; then
                verified=1
                break
            fi
            sleep 15
        done
    fi
    [[ "$verified" == 1 ]] || { echo "::warning::Drive verification failed; falling back to PixelDrain"; return 1; }
    local url
    url="$(timeout 90 "${rc[@]}" link "$target")"
    [[ "$url" =~ ^https://drive\.google\.com/(file/d/|open\?|uc\?) ]] || return 1
    printf 'DEADZONE_GOOGLE_DRIVE_URL=%s\nDEADZONE_RESULT_URL=%s\n' "$url" "$url" >> "$GITHUB_ENV"
    echo "[Drive] Verified upload: $url"
}

# --- PixelDrain fallback ----------------------------------------------------
pixeldrain_upload() {
    [[ -n ${PIXELDRAIN_API_KEY:-} ]] || { echo "::error::Missing PIXELDRAIN_API_KEY Actions secret"; return 1; }
    local local_size local_sha256 encoded_name api http_status file_id result_url
    local_size="$size"
    local_sha256="$sha"
    encoded_name="$(jq -nr --arg name "$filename" '$name | @uri')"
    api="https://pixeldrain.com/api/file"
    report_stage uploading "Uploading GamingPlus ROM to PixelDrain"
    echo "[PixelDrain] Uploading $filename ($local_size bytes)"
    if ! http_status="$(curl --silent --show-error --connect-timeout 30 --max-time 3600 \
        --user ":$PIXELDRAIN_API_KEY" --upload-file "out/$filename" \
        --output "$tmp/upload.json" --write-out '%{http_code}' "$api/$encoded_name")"; then
        echo "::error::PixelDrain transfer failed before receiving a response"
        return 1
    fi
    if [[ "$http_status" != 201 ]]; then
        local error_code
        error_code="$(jq -r '.value | strings | select(test("^[a-z0-9_]+$"))' "$tmp/upload.json" 2>/dev/null || true)"
        echo "::error::PixelDrain rejected upload (HTTP $http_status, ${error_code:-unknown_error})"
        return 1
    fi
    file_id="$(jq -er 'select(.success != false) | .id | strings | select(test("^[A-Za-z0-9_-]{1,128}\\z"))' "$tmp/upload.json" 2>/dev/null)" || file_id=""
    if [[ -z "$file_id" ]]; then
        echo "[PixelDrain] HTTP 201 without a usable file ID; checking the upload account"
        curl --fail --silent --show-error --connect-timeout 15 --max-time 45 \
            --retry 2 --retry-all-errors --retry-delay 3 \
            --user ":$PIXELDRAIN_API_KEY" --output "$tmp/files.json" \
            "https://pixeldrain.com/api/user/files" ||
            { echo "::error::PixelDrain accepted the upload but its account file list could not be read"; return 1; }
        file_id="$(jq -er --arg name "$filename" --arg hash "$local_sha256" --argjson size "$local_size" '
            [.files[] | select(.name == $name and .size == $size and .hash_sha256 == $hash and .availability == "")]
            | sort_by(.date_upload) | reverse
            | map(.id | strings | select(test("^[A-Za-z0-9_-]{1,128}\\z")))
            | first // empty
        ' "$tmp/files.json" 2>/dev/null)" ||
            { echo "::error::PixelDrain accepted the upload but no matching available file was found by name, size and SHA-256"; return 1; }
        echo "[PixelDrain] Recovered file ID from the account file list"
    fi
    curl --fail --silent --show-error --connect-timeout 15 --max-time 30 \
        --retry 3 --retry-all-errors --retry-delay 5 --output "$tmp/info.json" "$api/$file_id/info" ||
        { echo "::error::PixelDrain file metadata unavailable for $file_id"; return 1; }
    jq -e --arg name "$filename" --arg hash "$local_sha256" --argjson size "$local_size" \
        '.success == true and .name == $name and .size == $size and .hash_sha256 == $hash and .availability == ""' "$tmp/info.json" >/dev/null ||
        { echo "::error::PixelDrain file integrity or download availability could not be confirmed for $file_id"; return 1; }
    result_url="https://pixeldrain.com/u/$file_id"
    printf 'DEADZONE_PIXELDRAIN_URL=%s\nDEADZONE_RESULT_URL=%s\n' "$result_url" "$result_url" >> "$GITHUB_ENV"
    echo "[PixelDrain] Verified filename, size and SHA-256"
    echo "[PixelDrain] Download: $result_url"
}

dz_stage "Uploading ROM"
if ! drive_upload; then
    if [[ -n ${DEADZONE_REQUEST_ID:-} ]]; then
        :
    else
        python3 notify.py upload "$DEADZONE_REPO" "$DEADZONE_INPUT_URL" gamingplus "$DEADZONE_BUILDER_NAME" "$DEADZONE_BUILDER_ID" || true
    fi
    pixeldrain_upload
fi

dz_stage "Verifying Upload"
[[ "${DEADZONE_UPLOAD_VERIFIED:-}" == 1 && -n "${DEADZONE_RESULT_URL:-}" ]] || {
    echo "::error::Neither upload destination was verified"
    exit 1
}

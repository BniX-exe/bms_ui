#!/bin/bash
# BMS Arayüzü - macOS uygulama başlatıcısı (BMS Arayuzu.app/Contents/MacOS/BMSArayuzu)
#
# İlk açılışta bilgisayardaki Python 3 ile ~/Library/Application Support/BMS Arayuzu
# altında özel bir sanal ortam kurar ve gerekli kütüphaneleri indirir (1-3 dk,
# internet gerekir). Sonraki açılışlar doğrudan başlar. Terminal gerekmez.
# Kurulum ve çalışma günlükleri: ~/Library/Application Support/BMS Arayuzu/*.log

CONTENTS="$(cd "$(dirname "$0")/.." && pwd)"
RES="$CONTENTS/Resources"
SUPPORT="$HOME/Library/Application Support/BMS Arayuzu"
VENV="$SUPPORT/venv"
SETUP_LOG="$SUPPORT/kurulum.log"
RUN_LOG="$SUPPORT/calisma.log"
LOCK="$SUPPORT/kurulum.lock"
STAMP="$VENV/.bms_stamp"
TITLE="BMS Arayüzü"

mkdir -p "$SUPPORT"
# Finder'dan açılınca PATH çok kısa olur
export PATH="/opt/homebrew/bin:/usr/local/bin:/Library/Frameworks/Python.framework/Versions/Current/bin:/usr/bin:/bin:/usr/sbin:/sbin"
export LANG="${LANG:-tr_TR.UTF-8}"

dialog() {   # dialog "mesaj" "Düğme1" ["Düğme2"]  -> basılan düğme adı
    local msg; msg="$(printf '%b' "$1")"; shift
    local btns="" b
    for b in "$@"; do btns="$btns\"$b\", "; done
    btns="{${btns%, }}"
    osascript - "$msg" <<EOF 2>/dev/null
on run argv
    set r to display dialog (item 1 of argv) with title "$TITLE" buttons $btns default button 1
    return button returned of r
end run
EOF
}

find_python() {
    local c
    for c in ${BMS_PYTHON:-} /opt/homebrew/bin/python3 /opt/homebrew/bin/python3.1[0-9] \
             /usr/local/bin/python3 /usr/local/bin/python3.1[0-9] \
             /Library/Frameworks/Python.framework/Versions/3.*/bin/python3 \
             /usr/bin/python3; do
        [ -x "$c" ] || continue
        # /usr/bin/python3 Xcode araçları yoksa kurulum penceresi açar: önce kontrol et
        if [ "$c" = /usr/bin/python3 ] && ! /usr/bin/xcode-select -p >/dev/null 2>&1; then
            continue
        fi
        if "$c" -c 'import sys, venv, ensurepip; sys.exit(0 if sys.version_info >= (3, 9) else 1)' >/dev/null 2>&1; then
            echo "$c"; return 0
        fi
    done
    return 1
}

stamp_value() {
    { cat "$RES/requirements.txt"; echo "$1"; } | /sbin/md5 -q 2>/dev/null || cksum < "$RES/requirements.txt"
}

install_env() {
    local py="$1"
    # Başka bir açılış kuruyorsa bekletme, haber ver
    if ! mkdir "$LOCK" 2>/dev/null; then
        if [ -n "$(find "$LOCK" -maxdepth 0 -mmin +20 2>/dev/null)" ]; then
            rmdir "$LOCK" 2>/dev/null; mkdir "$LOCK" 2>/dev/null || true
        else
            dialog "Kurulum zaten sürüyor. Birkaç dakika sonra tekrar açın." "Tamam" >/dev/null
            exit 0
        fi
    fi
    trap 'rmdir "$LOCK" 2>/dev/null' EXIT

    # Bilgi penceresi (kurulum bitince kapanır)
    osascript -e "display dialog \"İlk açılış: gerekli bileşenler kuruluyor.\n\nBu işlem internet hızına göre 1-3 dakika sürer ve yalnızca bir kez yapılır. Bitince uygulama kendiliğinden açılacak.\" with title \"$TITLE\" buttons {\"Tamam\"} default button 1 giving up after 900" >/dev/null 2>&1 &
    local info_pid=$!

    {
        echo "=== Kurulum $(date) ==="
        echo "Python: $py ($("$py" --version 2>&1))"
        echo "macOS: $(sw_vers -productVersion 2>/dev/null)  $(uname -m)"
    } > "$SETUP_LOG"

    local ok=1
    rm -rf "$VENV"
    "$py" -m venv "$VENV" >>"$SETUP_LOG" 2>&1 || ok=0
    if [ $ok = 1 ]; then
        "$VENV/bin/python" -m pip install --disable-pip-version-check --upgrade pip >>"$SETUP_LOG" 2>&1
        "$VENV/bin/python" -m pip install --disable-pip-version-check -r "$RES/requirements.txt" >>"$SETUP_LOG" 2>&1 || ok=0
    fi
    if [ $ok = 1 ]; then
        "$VENV/bin/python" -c "import PySide6.QtWidgets, pyqtgraph, numpy, serial" >>"$SETUP_LOG" 2>&1 || ok=0
    fi
    kill "$info_pid" 2>/dev/null
    if [ $ok = 1 ]; then
        stamp_value "$py" > "$STAMP"
        echo "=== Kurulum tamam ===" >> "$SETUP_LOG"
        return 0
    fi
    echo "=== Kurulum BAŞARISIZ ===" >> "$SETUP_LOG"
    local r
    r=$(dialog "Kurulum tamamlanamadı. İnternet bağlantısını kontrol edip uygulamayı tekrar açın.\n\nAyrıntılar kurulum günlüğünde. Sorun sürerse bu günlüğü Claude'a gönderin." "Günlüğü göster" "Kapat")
    [ "$r" = "Günlüğü göster" ] && open -R "$SETUP_LOG"
    exit 1
}

# ---------------------------------------------------------------------------
PY_VENV="$VENV/bin/python"
need_install=0
if [ ! -x "$PY_VENV" ] || [ ! -f "$STAMP" ]; then
    need_install=1
else
    base_py="$(cat "$VENV/.bms_base" 2>/dev/null)"
    if [ "$(stamp_value "$base_py")" != "$(cat "$STAMP")" ]; then
        need_install=1
    elif ! "$PY_VENV" -c "import PySide6" >/dev/null 2>&1; then
        need_install=1   # Python güncellendi/silindi -> ortamı yeniden kur
    fi
fi

if [ $need_install = 1 ]; then
    PY="$(find_python)"
    if [ -z "$PY" ]; then
        r=$(dialog "Bu Mac'te Python 3 bulunamadı (3.10 veya üstü önerilir).\n\npython.org'dan macOS için Python'u indirip kurun, sonra BMS Arayüzü'nü tekrar açın. Kurulumu yalnızca bir kez yapmanız gerekir." "İndirme sayfasını aç" "Kapat")
        [ "$r" = "İndirme sayfasını aç" ] && open "https://www.python.org/downloads/macos/"
        exit 1
    fi
    install_env "$PY"
    echo "$PY" > "$VENV/.bms_base"
    stamp_value "$PY" > "$STAMP"
    rmdir "$LOCK" 2>/dev/null
    trap - EXIT
fi

# ---------------------------------------------------------------------------
export PYTHONPATH="$RES/app"
export BMS_ICON="$RES/icon.png"
export PYTHONDONTWRITEBYTECODE=1
cd "$HOME" || true
{ echo; echo "=== Başlatma $(date) ==="; } >> "$RUN_LOG"
exec "$PY_VENV" -m bms_ui "$@" >>"$RUN_LOG" 2>&1

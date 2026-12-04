#!/bin/sh
# Install (or reinstall) the two background jobs for the job tracker:
#   com.jobhunt.scrape  checks every watchlist board once an hour
#   com.jobhunt.web     keeps the page running at http://127.0.0.1:8777
# Undo with: sh ops/uninstall.sh
set -e
REPO="$(cd "$(dirname "$0")/.." && pwd)"
PY="$(command -v python3)"
DATA="${JOBHUNT_DATA:-$HOME/job-hunt-data}"   # your data folder; logs go there too, since they name companies
AGENTS="$HOME/Library/LaunchAgents"
mkdir -p "$AGENTS" "$DATA/logs"

write_plist() {  # label, args, extra keys
  cat > "$AGENTS/$1.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>$1</string>
  <key>ProgramArguments</key><array><string>$PY</string><string>-m</string>$2</array>
  <key>WorkingDirectory</key><string>$REPO</string>
  <key>EnvironmentVariables</key><dict><key>JOBHUNT_DATA</key><string>$DATA</string></dict>
  <key>StandardOutPath</key><string>$DATA/logs/$1.log</string>
  <key>StandardErrorPath</key><string>$DATA/logs/$1.log</string>
  $3
</dict></plist>
PLIST
  launchctl bootout "gui/$(id -u)/$1" 2>/dev/null || true
  launchctl bootstrap "gui/$(id -u)" "$AGENTS/$1.plist"
}

write_plist com.jobhunt.scrape "<string>tracker.scrape</string>" "<key>StartInterval</key><integer>3600</integer><key>RunAtLoad</key><true/>"
write_plist com.jobhunt.web "<string>tracker.web</string>" "<key>KeepAlive</key><true/><key>RunAtLoad</key><true/>"
echo "Installed. Page: http://127.0.0.1:8777   Data and logs: $DATA"

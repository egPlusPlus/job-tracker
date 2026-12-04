#!/bin/sh
# Stop and remove the job tracker's background jobs. The database and code stay.
for L in com.jobhunt.scrape com.jobhunt.web; do
  launchctl bootout "gui/$(id -u)/$L" 2>/dev/null || true
  rm -f "$HOME/Library/LaunchAgents/$L.plist"
done
echo "Removed."

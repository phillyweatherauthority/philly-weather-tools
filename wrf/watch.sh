# Posts the forecast while the model is still running: the first 24 hours, then every 6. usage: watch.sh WORK_DIR REPO
# An hour is ready once the file for the next hour exists. Any trouble here is only a missed early look.
W=$1; REPO=$2
for h in 24 30 36 42; do
  until [ "$(ls $W/wrfout_d02_* 2>/dev/null | wc -l)" -ge $((h + 2)) ]; do [ -f $W/stop ] && exit 0; sleep 20; done
  rm -rf $W/early; git clone -q --depth 1 -b run-data "$REPO" $W/early || continue
  grep -q "\"run\": \"$RUN\"" $W/early/runs.json && exit 0   # running again: keep the finished maps up until the new ones are done
  python wrf/publish.py $W $W/early $h || continue
  cd $W/early || exit 0
  rm -rf .git; git init -q -b run-data; git config user.name charts-bot; git config user.email actions@users.noreply.github.com
  git add -A; git commit -qm "Philly Run, first $h hours"
  git -c http.postBuffer=524288000 push -q -f "$REPO" HEAD:refs/heads/run-data && echo "posted $h hours $(date -u)"
  cd - >/dev/null
done

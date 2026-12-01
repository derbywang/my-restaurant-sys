#!/usr/bin/env bash
# Tests of backup.sh and health.sh without a server: docker, rclone, msmtp and systemctl are stand-ins that record what
# they were asked. Run: deploy/test.sh   (prints one line for each test; exit code 1 when one fails)
set -uo pipefail
here=$(cd "$(dirname "$0")" && pwd)
T=$(mktemp -d)
trap '[ -n "${KEEP:-}" ] || rm -rf "$T"' EXIT
mkdir -p "$T/bin" "$T/container" "$T/r2" "$T/backups" "$T/log" "$T/compose"
C="$T/container"   # stands for /home/frappe/frappe-bench/sites of the backend container

cat > "$T/bin/docker" <<'S'
#!/usr/bin/env bash
# docker compose <-f ...> <command> ... | docker stats ...
args=("$@"); map() { echo "${1//\/home\/frappe\/frappe-bench\/sites/$FAKE_CONTAINER}"; }
[ "$1" = stats ] && { echo "backend 410MiB / 1.758GiB"; echo "db 620MiB / 1.758GiB"; exit 0; }
shift; while [ "${1:-}" = -f ]; do shift 2; done
case "$1" in
	exec)
		shift 3   # exec -T backend
		if [ "$1" = bench ]; then
			site=$3
			[ "$4" = backup ] || { echo "bench $*" >> "$FAKE_LOG"; [ "$4" = execute ] && echo "0 failed, 1 warnings"; exit 0; }
			[ -n "${FAIL_BACKUP_OF:-}" ] && [ "$site" = "$FAIL_BACKUP_OF" ] && exit 1
			d="$FAKE_CONTAINER/$site/private/backups"; mkdir -p "$d"
			echo "sql of $site" > "$d/20261201_030000-${site//./_}-database.sql.gz"
			echo '{"encryption_key": "k"}' > "$d/20261201_030000-${site//./_}-site_config_backup.json"
		elif [ "$1" = bash ]; then bash -c "$(map "$3")" | sed "s#$FAKE_CONTAINER#/home/frappe/frappe-bench/sites#"
		elif [ "$1" = find ]; then shift; find "$(map "$1")" "${@:2}"
		fi ;;
	cp) src=$(map "${2#backend:}"); cp "$src" "$3" ;;
	ps) printf '%b' "${FAKE_PS:-backend running\ndb running\nconfigurator exited\n}" ;;
	logs) printf '%b' "${FAKE_NGINX_LOG:-}" ;;
esac
S
cat > "$T/bin/rclone" <<'S'
#!/usr/bin/env bash
[ -n "${FAIL_RCLONE:-}" ] && exit 1
case "$1" in copy) mkdir -p "$FAKE_R2/$(basename "$3")"; cp "$2" "$FAKE_R2/$(basename "$3")/" ;; delete) echo "rclone $*" >> "$FAKE_LOG" ;; esac
S
cat > "$T/bin/msmtp" <<'S'
#!/usr/bin/env bash
cat >> "$FAKE_MAIL"; echo "-----" >> "$FAKE_MAIL"
S
cat > "$T/bin/systemctl" <<'S'
#!/usr/bin/env bash
[ -z "${TUNNEL_DOWN:-}" ]
S
cat > "$T/bin/smartctl" <<'S'
#!/usr/bin/env bash
case "${FAKE_SSD:-nvme}" in
	nvme) printf 'SMART overall-health self-assessment test result: PASSED\nCritical Warning:                   %s\nAvailable Spare:                    %s%%\nAvailable Spare Threshold:          %s%%\nPercentage Used:                    %s%%\nData Units Written:                 1,234,567 [632 GB]\nPower On Hours:                     15,216\nUnsafe Shutdowns:                   %s\nMedia and Data Integrity Errors:    %s\n' "${SSD_CRIT:-0x00}" "${SSD_SPARE:-75}" "${SSD_THRESHOLD:-50}" "${SSD_USED:-3}" "${SSD_UNSAFE:-46}" "${SSD_ERRORS:-7}" ;;
	sata) printf 'SMART overall-health self-assessment test result: %s\nID# ATTRIBUTE_NAME FLAG VALUE WORST THRESH TYPE UPDATED WHEN_FAILED RAW_VALUE\n177 Wear_Leveling_Count 0x0013 094 094 000 Pre-fail Always - 61\n241 Total_LBAs_Written 0x0032 099 099 000 Old_age Always - 2000000000\n' "${SSD_HEALTH:-PASSED}" ;;
	silent) echo "nothing useful" ;;
esac
S
cat > "$T/bin/ip" <<'S'
#!/usr/bin/env bash
# ip -4 -o addr show: the loopback and the wired card (the address is FAKE_LAN, "none" = the card has no address)
echo "1: lo    inet 127.0.0.1/8 scope host lo"
[ "${FAKE_LAN:-192.168.50.10}" = none ] || echo "2: enp1s0    inet ${FAKE_LAN:-192.168.50.10}/24 brd 192.168.50.255 scope global dynamic enp1s0"
S
cat > "$T/bin/curl" <<'S'
#!/usr/bin/env bash
# health.sh asks the public entrance: the body, then the http code on a line of its own
printf '%s\n%s' "${FAKE_PUBLIC_BODY:-}" "${FAKE_PUBLIC_CODE:-404}"
S
chmod +x "$T/bin/"*
echo "the-passphrase-of-the-password-manager" > "$T/passphrase"
meminfo() { printf 'MemTotal: 8000000 kB\nMemAvailable: %d kB\nSwapTotal: 4194304 kB\nSwapFree: %d kB\n' $(($1 * 1024)) $(((4096 - $2) * 1024)) > "$T/meminfo"; }
cat > "$T/conf" <<S
COMPOSE_DIR=$T/compose
COMPOSE_FILES="-f compose.yaml"
SITES="rehearsal.test shop.test"
ACTIVE_SITE=rehearsal.test
MAIL_TO=owner@example.com
MAIL_FROM=server@example.com
SERVER_NAME=test-server
BACKUP_DIR=$T/backups
BACKUP_PASSPHRASE_FILE=$T/passphrase
RCLONE_REMOTE=r2:bucket
KEEP_LOCAL_DAYS=14
KEEP_REMOTE_DAYS=90
LOG_DIR=$T/log
KEEP_LOG_DAYS=7
MIN_AVAILABLE_MB=1000
MAX_SWAP_USED_MB=1000
MAX_DISK_PERCENT=101
MAX_BACKUP_AGE_HOURS=26
SLOW_SECONDS=2
ALERT_REPEAT_HOURS=6
SSD_DEVICE=/dev/fake
MAX_SSD_USED_PERCENT=80
SSD_BASELINE_MEDIA_ERRORS=7
SSD_BASELINE_SPARE=75
SSD_BASELINE_UNSAFE=46
ALERT_CONSECUTIVE=2
S
export PATH="$T/bin:$PATH" URY_DEPLOY_CONF="$T/conf" FAKE_CONTAINER="$C" FAKE_R2="$T/r2" FAKE_MAIL="$T/mail" FAKE_LOG="$T/calls" MEMINFO="$T/meminfo"
fails=0
ok() { if eval "$2"; then echo "ok    $1"; else echo "FAIL  $1"; fails=$((fails + 1)); fi; }
reset() { rm -rf "$T/mail" "$T/calls" "$T/log" "$T/backups" "$T/r2"; mkdir -p "$T/backups" "$T/r2" "$T/log"; : > "$T/mail"; meminfo 3000 100; }

# ------------------------------------------------------------------ backup.sh
reset; "$here/backup.sh" > "$T/out" 2>&1; code=$?
set_file=$(ls "$T"/backups/shop.test/*.tar.enc 2>/dev/null | head -1)
ok "backup: both sites, exit 0" '[ $code = 0 ] && [ -n "$set_file" ] && ls "$T"/backups/rehearsal.test/*.tar.enc >/dev/null'
ok "backup: the set is encrypted (the plain text is not in the file)" '! grep -q "sql of shop" "$set_file" && ! grep -q encryption_key "$set_file"'
ok "backup: it decrypts with the passphrase into the two files of the set" \
	'[ "$(openssl enc -d -aes-256-cbc -pbkdf2 -iter 600000 -pass file:$T/passphrase -in "$set_file" | tar -t | sort | tr "\n" " ")" = "20261201_030000-shop_test-database.sql.gz 20261201_030000-shop_test-site_config_backup.json " ]'
ok "backup: a wrong passphrase does not open it" '! openssl enc -d -aes-256-cbc -pbkdf2 -iter 600000 -pass pass:wrong -in "$set_file" 2>/dev/null | tar -t >/dev/null 2>&1'
ok "backup: only the owner can read the set" '[ "$(stat -c %a "$set_file")" = 600 ]'
ok "backup: copied to R2, old remote sets asked to be removed" 'ls "$T"/r2/shop.test/*.tar.enc >/dev/null && grep -q "rclone delete --min-age 90d r2:bucket/shop.test/" "$T/calls"'
ok "backup: the time of the success is written, no mail" '[ -s "$T/backups/last-success" ] && [ ! -s "$T/mail" ]'

reset; FAIL_BACKUP_OF=shop.test "$here/backup.sh" > "$T/out" 2>&1; code=$?
ok "backup: one site fails -> exit 1, a mail names it, the other site is still backed up, no success time" \
	'[ $code = 1 ] && grep -q "shop.test" "$T/mail" && ls "$T"/backups/rehearsal.test/*.tar.enc >/dev/null && [ ! -e "$T/backups/last-success" ]'
reset; FAIL_RCLONE=1 "$here/backup.sh" > "$T/out" 2>&1; code=$?
ok "backup: R2 cannot be reached -> exit 1 and a mail" '[ $code = 1 ] && grep -q "备份失败" "$T/mail"'
reset; mv "$T/passphrase" "$T/p"; "$here/backup.sh" > "$T/out" 2>&1; code=$?; mv "$T/p" "$T/passphrase"
ok "backup: no passphrase file -> nothing is made, a mail" '[ $code = 1 ] && [ -z "$(ls "$T"/backups)" ] && grep -q "加密密码" "$T/mail"'

# ------------------------------------------------------------------ health.sh
reset; now_stamp() { date '+%Y-%m-%d %H:%M:%S' > "$T/backups/last-success"; }; now_stamp
export FAKE_NGINX_LOG='1.2.3.4 [t] "POST /api/method/ury.ury.api.self_ordering.add_customer_items HTTP/1.1" 200 10 rt=0.412\n1.2.3.4 [t] "POST /api/method/ury.ury_pos.api.sync_order HTTP/1.1" 200 10 rt=2.750\n1.2.3.4 [t] "GET /assets/x.js HTTP/1.1" 200 10 rt=9.000\n'
"$here/health.sh" record > "$T/out" 2>&1; code=$?
log_file=$(ls "$T"/log/health-*.log)
ok "health: all well -> a block in the log, no mail" '[ $code = 0 ] && grep -q "available_mb=3000 swap_used_mb=100" "$log_file" && grep -q "backend 410MiB" "$log_file" && [ ! -s "$T/mail" ]'
ok "health: the orders are timed (2 orders, 1 slower than 2 s; other requests are not counted)" 'grep -q "count=2 slow=1 p95=0.412s max=2.750s" "$log_file"'
reset; now_stamp; meminfo 600 100; "$here/health.sh" record > "$T/out" 2>&1; "$here/health.sh" record > "$T/out" 2>&1
ok "health: little memory in two checks in a row -> a mail" 'grep -q "内存不足" "$T/mail" && grep -q "600 MB" "$T/mail"'
"$here/health.sh" record > "$T/out" 2>&1
ok "health: the same alert is not mailed again within the hours set" '[ "$(grep -c "^Subject:" "$T/mail")" = 1 ]'
reset; now_stamp; meminfo 3000 1500; "$here/health.sh" record > "$T/out" 2>&1; "$here/health.sh" record > "$T/out" 2>&1
ok "health: much swap in two checks in a row -> a mail" 'grep -q "交换区" "$T/mail"'
reset; "$here/health.sh" record > "$T/out" 2>&1
ok "health: no backup recorded -> a mail" 'grep -q "备份过期" "$T/mail"'
reset; now_stamp; FAKE_PS='backend running\ndb exited\nconfigurator exited\n' "$here/health.sh" record > "$T/out" 2>&1
ok "health: a stopped service -> a mail that names it (the configurator is meant to have ended)" 'grep -q "db(exited)" "$T/mail" && ! grep -q "configurator" "$T/mail"'
reset; now_stamp; TUNNEL_DOWN=1 "$here/health.sh" record > "$T/out" 2>&1
ok "health: the tunnel is down -> a mail" 'grep -q "Tunnel" "$T/mail"'
{ cat "$T/conf"; echo 'CHECK_TUNNEL=0'; } > "$T/conf-no-tunnel"
reset; now_stamp; URY_DEPLOY_CONF="$T/conf-no-tunnel" TUNNEL_DOWN=1 "$here/health.sh" record > "$T/out" 2>&1; code=$?
cp "$T/mail" "$T/mail-of-record"; URY_DEPLOY_CONF="$T/conf-no-tunnel" TUNNEL_DOWN=1 "$here/health.sh" daily > "$T/out" 2>&1
ok "health: CHECK_TUNNEL=0 and the tunnel is down -> no mail, and the daily mail says that the check is off" \
	'[ $code = 0 ] && [ ! -s "$T/mail-of-record" ] && ! grep -q "Tunnel 不在线" "$T/mail" && grep -q "^Tunnel 检查：已关闭$" "$T/mail"'
reset; now_stamp; TUNNEL_DOWN=1 "$here/health.sh" record > "$T/out" 2>&1; TUNNEL_DOWN=1 "$here/health.sh" daily > "$T/out" 2>&1
ok "health: CHECK_TUNNEL not set and the tunnel is down -> the mail as before, and the daily mail does not say that the check is off" \
	'grep -q "^Subject:.*Tunnel 不在线" "$T/mail" && grep -q "每日报告" "$T/mail" && ! grep -q "已关闭" "$T/mail"'
reset; now_stamp; "$here/health.sh" record > "$T/out" 2>&1
ok "health: the SSD of an NVMe drive is in the log (life used, written, self test), no mail" 'grep -q "ssd: used_percent=3 written=632_GB health=PASSED" "$T"/log/health-*.log && [ ! -s "$T/mail" ]'
reset; now_stamp; FAKE_SSD=sata "$here/health.sh" record > "$T/out" 2>&1
ok "health: a SATA SSD: the life used comes from the attribute of the life left" 'grep -q "ssd: used_percent=6 written=1024_GB health=PASSED" "$T"/log/health-*.log'
reset; now_stamp; SSD_USED=85 "$here/health.sh" record > "$T/out" 2>&1
ok "health: an SSD near its end -> a mail" 'grep -q "SSD 寿命将尽" "$T/mail" && grep -q "85%" "$T/mail"'
reset; now_stamp; FAKE_SSD=sata SSD_HEALTH=FAILED "$here/health.sh" record > "$T/out" 2>&1
ok "health: the self test of the SSD fails -> a mail" 'grep -q "SSD 自检不通过" "$T/mail"'
reset; now_stamp; FAKE_SSD=silent "$here/health.sh" record > "$T/out" 2>&1; code=$?
ok "health: a drive that says nothing is not an alert" '[ $code = 0 ] && grep -q "ssd: used_percent=? written=? health=?" "$T"/log/health-*.log && [ ! -s "$T/mail" ]'
reset; now_stamp; "$here/health.sh" daily > "$T/out" 2>&1
ok "health: the daily mail is sent when all is well, with the result of deploy_check" 'grep -q "每日报告" "$T/mail" && grep -q "0 failed" "$T/mail"'
touch -d '9 days ago' "$T/log/health-2026-01-01.log"; "$here/health.sh" record > "$T/out" 2>&1
ok "health: logs older than a week are removed" '[ ! -e "$T/log/health-2026-01-01.log" ]'

# ------------------------------------------------------------------ health.sh: the drive that gets worse (2026-11-21)
# Integrity Errors, Available Spare, Unsafe Shutdowns and Critical Warning only go one way: the first reading that is worse than
# the baseline is a mail (no waiting for a second one); the same value is mailed once. Memory and swap go up and down: two checks in a row.
conf_with() { sed "$1" "$T/conf" > "$T/conf2"; export URY_DEPLOY_CONF="$T/conf2"; }
conf_back() { export URY_DEPLOY_CONF="$T/conf"; }
reset; now_stamp; "$here/health.sh" record > "$T/out" 2>&1
ok "ssd: at the baseline -> no mail; the log has what the drive says (critical warning, spare, threshold, errors, unsafe shutdowns, hours)" \
	'[ ! -s "$T/mail" ] && grep -q "ssd: used_percent=3 written=632_GB health=PASSED critical_warning=0x00 spare=75 spare_threshold=50 media_errors=7 unsafe_shutdowns=46 power_on_hours=15216" "$T"/log/health-*.log'
reset; now_stamp; SSD_ERRORS=8 "$here/health.sh" record > "$T/out" 2>&1
ok "ssd: one more Integrity Error than the baseline -> a mail at the first reading, with the values" 'grep -q "^Subject:.*硬盘在恶化，需要换盘" "$T/mail" && grep -q "Integrity Errors.*8.*基线.*7" "$T/mail"'
SSD_ERRORS=8 "$here/health.sh" record > "$T/out" 2>&1
ok "ssd: the same worse value is mailed once" '[ "$(grep -c "^Subject:.*硬盘在恶化" "$T/mail")" = 1 ]'
SSD_ERRORS=9 "$here/health.sh" record > "$T/out" 2>&1
ok "ssd: a still worse value is mailed again" '[ "$(grep -c "^Subject:.*硬盘在恶化" "$T/mail")" = 2 ]'
reset; now_stamp; SSD_SPARE=74 "$here/health.sh" record > "$T/out" 2>&1
ok "ssd: Available Spare one below the baseline -> a mail" 'grep -q "^Subject:.*硬盘在恶化" "$T/mail" && grep -q "Available Spare.*74.*基线.*75" "$T/mail"'
reset; now_stamp; conf_with 's/^SSD_BASELINE_SPARE=75/SSD_BASELINE_SPARE=40/'; SSD_SPARE=50 "$here/health.sh" record > "$T/out" 2>&1; conf_back
ok "ssd: a spare that has come down to the threshold is a mail even when it is not below the baseline" 'grep -q "^Subject:.*硬盘在恶化" "$T/mail" && grep -q "阈值" "$T/mail"'
reset; now_stamp; SSD_CRIT=0x01 "$here/health.sh" record > "$T/out" 2>&1
ok "ssd: a Critical Warning that is not 0x00 -> a mail" 'grep -q "^Subject:.*硬盘在恶化" "$T/mail" && grep -q "Critical Warning" "$T/mail"'
reset; now_stamp; SSD_ERRORS=6 SSD_SPARE=76 SSD_UNSAFE=40 "$here/health.sh" record > "$T/out" 2>&1
ok "ssd: values better than the baseline (another drive, a reading that is lower) are not an alert" '[ ! -s "$T/mail" ]'
reset; now_stamp; conf_with '/^SSD_BASELINE_/d'; SSD_ERRORS=99 SSD_SPARE=10 SSD_UNSAFE=999 "$here/health.sh" record > "$T/out" 2>&1; conf_back
ok "ssd: without a baseline in the conf nothing is compared (a mail only for the life used and the self test)" '[ ! -s "$T/mail" ]'
reset; now_stamp; FAKE_SSD=sata "$here/health.sh" record > "$T/out" 2>&1
ok "ssd: a SATA drive has none of these values: no mail, and the log line has no empty fields" '[ ! -s "$T/mail" ] && ! grep -q "media_errors=" "$T"/log/health-*.log'
reset; now_stamp; SSD_USED=85 SSD_ERRORS=8 "$here/health.sh" record > "$T/out" 2>&1
ok "ssd: the life used and a worse drive are two alerts, not one" 'grep -q "SSD 寿命将尽" "$T/mail" && grep -q "硬盘在恶化" "$T/mail"'

# an unsafe shutdown (the power went): a mail for each increase, once; without a mailbox only the log and the reports say it
reset; now_stamp; conf_with 's/^MAIL_TO=.*/MAIL_TO=shop-owner@test.local/'
SSD_UNSAFE=47 "$here/health.sh" record > "$T/out" 2>&1
ok "unsafe: one more than the baseline -> one mail that says the server lost power; it is not the 'drive getting worse' alert" \
	'[ "$(grep -c "^Subject:" "$T/mail")" = 1 ] && grep -q "^Subject:.*意外断电" "$T/mail" && ! grep -q "硬盘在恶化" "$T/mail" && grep -q "46.*47" "$T/mail"'
SSD_UNSAFE=47 "$here/health.sh" record > "$T/out" 2>&1
ok "unsafe: the same count is not mailed again" '[ "$(grep -c "^Subject:.*意外断电" "$T/mail")" = 1 ]'
SSD_UNSAFE=48 "$here/health.sh" record > "$T/out" 2>&1
ok "unsafe: the next increase is mailed once more" '[ "$(grep -c "^Subject:.*意外断电" "$T/mail")" = 2 ]'
conf_back
reset; now_stamp; SSD_UNSAFE=47 "$here/health.sh" record > "$T/out" 2>&1
ok "unsafe: the mailbox is not set yet (the example address) -> no mail, the log says it" '[ ! -s "$T/mail" ] && grep -q "unsafe_shutdowns=47" "$T"/log/health-*.log'
conf_with 's/^MAIL_TO=.*/MAIL_TO=shop-owner@test.local/'; SSD_UNSAFE=47 "$here/health.sh" record > "$T/out" 2>&1
ok "unsafe: when the mailbox is set later, what was lost before is not mailed (only the next increase is)" '[ ! -s "$T/mail" ]'
SSD_UNSAFE=48 "$here/health.sh" record > "$T/out" 2>&1; conf_back
ok "unsafe: ... and the next increase is" 'grep -q "^Subject:.*意外断电" "$T/mail"'

# memory and swap fluctuate: a single reading is not an alert; two checks in a row are; a good reading in between starts again
reset; now_stamp; meminfo 600 100; "$here/health.sh" record > "$T/out" 2>&1
ok "debounce: little memory at one check only -> no mail" '[ ! -s "$T/mail" ]'
meminfo 3000 100; "$here/health.sh" record > "$T/out" 2>&1; meminfo 600 100; "$here/health.sh" record > "$T/out" 2>&1
ok "debounce: low, good, low -> still no mail (the good reading started it again)" '[ ! -s "$T/mail" ]'
"$here/health.sh" record > "$T/out" 2>&1
ok "debounce: two low checks in a row -> the mail" 'grep -q "内存不足" "$T/mail"'
reset; now_stamp; meminfo 3000 1500; "$here/health.sh" record > "$T/out" 2>&1
ok "debounce: much swap at one check only -> no mail" '[ ! -s "$T/mail" ]'
# what does not fluctuate, or must not wait, is mailed at the first check
reset; now_stamp; FAKE_PS='backend exited\ndb running\nconfigurator exited\n' "$here/health.sh" record > "$T/out" 2>&1
ok "no debounce: a service that is not running -> a mail at the first check (the POS may be down)" 'grep -q "backend(exited)" "$T/mail"'
reset; "$here/health.sh" record > "$T/out" 2>&1
ok "no debounce: the backup that is too old -> a mail at the first check" 'grep -q "备份过期" "$T/mail"'
reset; now_stamp; conf_with 's/^MAX_DISK_PERCENT=.*/MAX_DISK_PERCENT=1/'; "$here/health.sh" record > "$T/out" 2>&1; conf_back
ok "no debounce: the disk that is full -> a mail at the first check" 'grep -q "磁盘空间不足" "$T/mail"'
reset; now_stamp; "$here/health.sh" daily > "$T/out" 2>&1
ok "daily: the mail says the drive (Integrity Errors, Available Spare, unsafe shutdowns, each with its baseline)" 'grep -q "Integrity Errors 7（基线 7）" "$T/mail" && grep -q "Available Spare 75%（基线 75%）" "$T/mail" && grep -q "意外断电 46（基线 46）" "$T/mail"'

# ------------------------------------------------------------------ health.sh: what the stability report needs
reset; now_stamp
export FAKE_NGINX_LOG='1.2.3.4 [2026-12-14T19:42:11+09:00] "POST /api/method/ury.ury_pos.api.sync_order HTTP/1.1" 200 10 rt=0.640\n1.2.3.4 [2026-12-14T19:43:02+09:00] "POST /api/method/ury.ury.api.self_ordering.add_customer_items HTTP/1.1" 200 10 rt=1.250\n1.2.3.4 [2026-12-14T19:43:30+09:00] "GET /assets/x.js HTTP/1.1" 200 10 rt=9.000\n'
"$here/health.sh" record > "$T/out" 2>&1
ok "health: the total memory is in the block (the report needs the memory in use)" 'grep -q "available_mb=3000 swap_used_mb=100 mem_total_mb=7812" "$T"/log/health-*.log'
ok "health: each order is kept with its time and seconds (the report needs them, not an hour's p95)" \
	'[ "$(cat "$T"/log/order-times-*.log)" = "2026-12-14 19:42:11 0.640
2026-12-14 19:43:02 1.250" ]'
touch -d '9 days ago' "$T/log/order-times-2026-01-01.log"; "$here/health.sh" record > "$T/out" 2>&1
ok "health: the order times older than the days kept are removed too" '[ ! -e "$T/log/order-times-2026-01-01.log" ]'
unset FAKE_NGINX_LOG

# ------------------------------------------------------------------ stability_report.sh
# helpers: a health block every hour from <start> for <hours> hours, `avail`/`swap`/`total` given as functions of the hour h
# (GNU date reads "08:00:00 +25 hours" as the time zone +25: the sums are made on the seconds)
addsec() { TZ=UTC date -d "@$(($(TZ=UTC date -d "$1" +%s) + $2))" '+%Y-%m-%d %H:%M:%S'; }
mkhealth() { # start "YYYY-MM-DD HH:MM:SS", hours, avail-expr, swap-expr, used-expr (MB in use)
	local start=$1 hours=$2 a=$3 sw=$4 u=$5 h t used avail
	mkdir -p "$T/log"
	for h in $(seq 0 "$hours"); do
		t=$(addsec "$start" $((h * 3600)))
		used=$(eval "echo \$(($u))"); avail=$((8000 - used)); [ -n "$a" ] && avail=$(eval "echo \$(($a))")
		echo "== $t available_mb=$avail swap_used_mb=$(eval "echo \$(($sw))") mem_total_mb=8000 load=0.1 0.1 0.1 disk_percent=20" >> "$T/log/health-${t%% *}.log"
	done
}
mkorders() { # start, n-fast, fast-seconds, n-slow, slow-seconds   (one order a minute, the slow ones last)
	local start=$1 nf=$2 vf=$3 ns=$4 vs=$5 i t n=0
	mkdir -p "$T/log"
	for i in $(seq 1 "$nf") $(seq 1 "$ns"); do
		n=$((n + 1)); t=$(addsec "$start" $((n * 60)))
		if [ "$n" -le "$nf" ]; then echo "$t $vf"; else echo "$t $vs"; fi >> "$T/log/order-times-${t%% *}.log"
	done
}
report() { STABILITY_FROM="2026-12-14 08:00:00" "$here/stability_report.sh" "$@" > "$T/rep" 2>&1; echo $?; }
START="2026-12-14 08:00:00"

reset; mkhealth "$START" 96 "" "100" "4000"; mkorders "2026-12-14 09:00:00" 300 0.6 0 0
code=$(report conclusion --to "2026-12-18 08:00:00")
ok "report: four days, everything inside the limits -> all pass, exit 0" '[ "$code" = 0 ] && grep -q "全部合格" "$T/rep" && ! grep -q "不合格" "$T/rep"'
ok "report: it says what it measured (lowest available memory, most swap, p95 with the number of orders, the growth)" \
	'grep -q "可用内存最低 4000 MB" "$T/rep" && grep -q "交换区最多用 100 MB" "$T/rep" && grep -q "下单 p95 0.6 秒（300 单" "$T/rep" && grep -q "内存增长 0.0%" "$T/rep"'

reset; mkhealth "$START" 96 "" "100" "4000"; mkorders "2026-12-14 09:00:00" 300 0.6 0 0
mkhealth "2026-12-15 03:00:00" 0 "1500" "100" "6500"
code=$(report conclusion --to "2026-12-18 08:00:00")
ok "report: available memory of exactly 1500 MB passes (the limit is 'at least 1500')" '[ "$code" = 0 ] && grep -q "可用内存最低 1500 MB.*合格" "$T/rep"'
reset; mkhealth "$START" 96 "" "100" "4000"; mkorders "2026-12-14 09:00:00" 300 0.6 0 0; mkhealth "2026-12-15 03:00:00" 0 "1499" "100" "6501"
code=$(report conclusion --to "2026-12-18 08:00:00")
ok "report: 1499 MB fails, exit 1, and it names the criterion" '[ "$code" = 1 ] && grep -q "可用内存最低 1499 MB.*不合格" "$T/rep"'

reset; mkhealth "$START" 96 "" "500" "4000"; mkorders "2026-12-14 09:00:00" 300 0.6 0 0
code=$(report conclusion --to "2026-12-18 08:00:00")
ok "report: swap of exactly 500 MB passes" '[ "$code" = 0 ] && grep -q "交换区最多用 500 MB.*合格" "$T/rep"'
reset; mkhealth "$START" 96 "" "501" "4000"; mkorders "2026-12-14 09:00:00" 300 0.6 0 0
code=$(report conclusion --to "2026-12-18 08:00:00")
ok "report: 501 MB of swap fails" '[ "$code" = 1 ] && grep -q "交换区最多用 501 MB.*不合格" "$T/rep"'

# p95 by the nearest rank: of 100 orders the 95th slowest-but-five
reset; mkhealth "$START" 96 "" "100" "4000"; mkorders "2026-12-14 09:00:00" 95 1.0 5 3.0
code=$(report conclusion --to "2026-12-18 08:00:00")
ok "report: for reference it shows the slowest order and how many took more than 2 seconds (not a criterion)" 'grep -q "参考：最慢一单 3.0 秒，超过 2 秒的 5 单" "$T/rep"'
ok "report: 95 orders at 1.0 s and 5 at 3.0 s -> p95 is 1.0 s, passes (the slowest 5% may be slow)" '[ "$code" = 0 ] && grep -q "下单 p95 1.0 秒（100 单" "$T/rep"'
reset; mkhealth "$START" 96 "" "100" "4000"; mkorders "2026-12-14 09:00:00" 94 1.0 6 3.0
code=$(report conclusion --to "2026-12-18 08:00:00")
ok "report: 94 at 1.0 s and 6 at 3.0 s -> p95 is 3.0 s, fails" '[ "$code" = 1 ] && grep -q "下单 p95 3.0 秒.*不合格" "$T/rep"'
reset; mkhealth "$START" 96 "" "100" "4000"; mkorders "2026-12-14 09:00:00" 95 1.0 6 3.0
code=$(report conclusion --to "2026-12-18 08:00:00")
ok "report: 101 orders, the 96th is the p95 (the rank is rounded UP): 95 at 1.0 s and 6 at 3.0 s -> 3.0 s, fails" '[ "$code" = 1 ] && grep -q "下单 p95 3.0 秒（101 单" "$T/rep"'
reset; mkhealth "$START" 96 "" "100" "4000"; mkorders "2026-12-14 09:00:00" 100 1.5 0 0
code=$(report conclusion --to "2026-12-18 08:00:00")
ok "report: p95 of exactly 1.5 s passes" '[ "$code" = 0 ] && grep -q "下单 p95 1.5 秒.*合格" "$T/rep"'
reset; mkhealth "$START" 96 "" "100" "4000"; mkorders "2026-12-14 09:00:00" 100 1.51 0 0
code=$(report conclusion --to "2026-12-18 08:00:00")
ok "report: p95 of 1.51 s fails" '[ "$code" = 1 ] && grep -q "下单 p95 1.51 秒.*不合格" "$T/rep"'

# growth: the median of the first 12 hours against the median of the last 12 hours
grow() { reset; mkhealth "$START" 96 "" "100" "4000 + h * $1 / 96"; mkorders "2026-12-14 09:00:00" 300 0.6 0 0; report conclusion --to "2026-12-18 08:00:00"; }
code=$(grow 0)
ok "report: no growth" '[ "$code" = 0 ] && grep -q "内存增长 0.0%" "$T/rep"'
mkhealth_growth() { reset; mkhealth "$START" 96 "" "100" "$1"; mkorders "2026-12-14 09:00:00" 300 0.6 0 0; }
mkhealth_growth "h < 12 ? 4000 : (h > 84 ? 4800 : 4400)"; code=$(report conclusion --to "2026-12-18 08:00:00")
ok "report: +20% exactly (4000 -> 4800 MB) passes" '[ "$code" = 0 ] && grep -q "内存增长 +20.0%.*合格" "$T/rep"'
mkhealth_growth "h < 12 ? 4000 : (h > 84 ? 4810 : 4400)"; code=$(report conclusion --to "2026-12-18 08:00:00")
ok "report: +20.25% fails" '[ "$code" = 1 ] && grep -q "内存增长 +20.2%.*不合格\|内存增长 +20.3%.*不合格" "$T/rep"'

# what is not enough data is not a verdict
reset; mkhealth "$START" 48 "" "100" "4000"; mkorders "2026-12-14 09:00:00" 300 0.6 0 0
code=$(report conclusion --to "2026-12-16 08:00:00")
ok "report: the conclusion with only two days -> 'not enough data', exit 2, and it does not say pass" '[ "$code" = 2 ] && grep -q "数据不足" "$T/rep" && ! grep -q "全部合格" "$T/rep"'
reset; mkhealth "$START" 30 "" "100" "4000"; mkorders "2026-12-14 09:00:00" 300 0.6 0 0
code=$(report preliminary --to "2026-12-15 14:00:00")
ok "report: the preliminary of 12/15 works with one day and a half, and says it is preliminary" '[ "$code" = 0 ] && grep -q "初步" "$T/rep" && grep -q "可用内存最低 4000 MB" "$T/rep"'
reset; mkhealth "$START" 10 "" "100" "4000"; mkorders "2026-12-14 09:00:00" 300 0.6 0 0
code=$(report preliminary --to "2026-12-14 18:00:00")
ok "report: under a day the growth is 'not enough data' (it needs a first and a last 12 hours)" 'grep -q "内存增长.*数据不足" "$T/rep"'
reset; mkhealth "$START" 96 "" "100" "4000"; mkorders "2026-12-14 09:00:00" 10 0.6 0 0
code=$(report conclusion --to "2026-12-18 08:00:00")
ok "report: ten orders are too few for a p95: not enough data, not a pass" '[ "$code" = 2 ] && grep -q "下单 p95.*数据不足" "$T/rep"'

# the warnings of the preliminary (docs/design/launch-plan.md 0.0: change the machine that night)
reset; mkhealth "$START" 30 "1900" "100" "6100"; mkorders "2026-12-14 09:00:00" 300 0.6 0 0
code=$(report preliminary --to "2026-12-15 14:00:00")
ok "report: preliminary with less than 2000 MB available -> a warning to think of another machine" 'grep -q "要注意" "$T/rep" && grep -q "2000 MB" "$T/rep"'
reset; mkhealth "$START" 30 "" "h * 10" "4000"; mkorders "2026-12-14 09:00:00" 300 0.6 0 0
code=$(report preliminary --to "2026-12-15 14:00:00")
ok "report: preliminary with the swap rising -> a warning" 'grep -q "要注意" "$T/rep" && grep -q "交换区在增长" "$T/rep"'
reset; mkhealth "$START" 48 "" "100" "4000 + h * 20"; mkorders "2026-12-14 09:00:00" 300 0.6 0 0
code=$(report preliminary --to "2026-12-16 08:00:00")
ok "report: preliminary with the memory growing more than 5% a day -> a warning" 'grep -q "要注意" "$T/rep" && grep -q "每天" "$T/rep"'

# only the window counts
reset; mkhealth "2026-12-13 08:00:00" 5 "200" "900" "7800"; mkhealth "$START" 96 "" "100" "4000"; mkorders "2026-12-14 09:00:00" 300 0.6 0 0
code=$(report conclusion --to "2026-12-18 08:00:00")
ok "report: what was logged before the window (the days of the setting up) is not counted" '[ "$code" = 0 ] && grep -q "可用内存最低 4000 MB" "$T/rep"'
reset; mkhealth "$START" 96 "" "100" "4000"; mkorders "2026-12-14 09:00:00" 300 0.6 0 0; echo "2026-12-14 09:10:00 0.6" >> "$T/log/order-times-2026-12-14.log"
code=$(report conclusion --to "2026-12-18 08:00:00")
ok "report: an order logged twice (two hourly runs that overlap) is counted once" 'grep -q "300 单" "$T/rep"'

# mail
reset; mkhealth "$START" 96 "" "100" "4000"; mkorders "2026-12-14 09:00:00" 300 0.6 0 0
STABILITY_FROM="$START" "$here/stability_report.sh" conclusion --to "2026-12-18 08:00:00" --mail > "$T/rep" 2>&1
ok "report: --mail sends the report once, with the verdict in the subject" '[ "$(grep -c "^Subject:" "$T/mail")" = 1 ] && grep -q "^Subject:.*稳定性" "$T/mail" && grep -q "全部合格" "$T/mail"'
reset; code=$(report conclusion --to "2026-12-18 08:00:00")
ok "report: no log at all -> not enough data (exit 2), never a pass" '[ "$code" = 2 ] && ! grep -q "全部合格" "$T/rep"'

# the drive in the report (2026-11-21): worse than the baseline = a failed criterion, in red; an unsafe shutdown is a note
mkssd() { # start, hours, "key=value ..." the ssd fields of every block (written after the block of each hour)
	local start=$1 hours=$2 fields=$3 h t
	for h in $(seq 0 "$hours"); do
		t=$(addsec "$start" $((h * 3600)))
		echo "ssd: used_percent=4 written=19.5_TB health=PASSED $fields" >> "$T/log/health-${t%% *}.log"
	done
}
BASE="critical_warning=0x00 spare=75 spare_threshold=50 media_errors=7 unsafe_shutdowns=46 power_on_hours=15216"
reset; mkhealth "$START" 96 "" "100" "4000"; mkorders "2026-12-14 09:00:00" 300 0.6 0 0; mkssd "$START" 96 "$BASE"
code=$(report conclusion --to "2026-12-18 08:00:00")
ok "report/ssd: at the baseline -> the drive is listed with the baseline and passes" '[ "$code" = 0 ] && grep -q "硬盘" "$T/rep" && grep -q "Integrity Errors 7（基线 7）" "$T/rep" && grep -q "Available Spare 75%（基线 75%）" "$T/rep" && ! grep -q "硬盘在恶化" "$T/rep"'
reset; mkhealth "$START" 96 "" "100" "4000"; mkorders "2026-12-14 09:00:00" 300 0.6 0 0; mkssd "$START" 90 "$BASE"; mkssd "2026-12-18 03:00:00" 5 "${BASE/media_errors=7/media_errors=8}"
code=$(report conclusion --to "2026-12-18 08:00:00")
ok "report/ssd: Integrity Errors above the baseline at the end -> not passed, exit 1, '硬盘在恶化，需要换盘', first and last value shown" \
	'[ "$code" = 1 ] && grep -q "【红】.*硬盘在恶化，需要换盘" "$T/rep" && grep -q "Integrity Errors.*7.*8" "$T/rep"'
reset; mkhealth "$START" 96 "" "100" "4000"; mkorders "2026-12-14 09:00:00" 300 0.6 0 0; mkssd "$START" 96 "${BASE/spare=75/spare=74}"
code=$(report conclusion --to "2026-12-18 08:00:00")
ok "report/ssd: Available Spare below the baseline -> not passed" '[ "$code" = 1 ] && grep -q "硬盘在恶化，需要换盘" "$T/rep"'
reset; mkhealth "$START" 96 "" "100" "4000"; mkorders "2026-12-14 09:00:00" 300 0.6 0 0; mkssd "$START" 96 "${BASE/critical_warning=0x00/critical_warning=0x04}"
code=$(report conclusion --to "2026-12-18 08:00:00")
ok "report/ssd: a Critical Warning -> not passed" '[ "$code" = 1 ] && grep -q "硬盘在恶化，需要换盘" "$T/rep"'
reset; mkhealth "$START" 96 "" "100" "4000"; mkorders "2026-12-14 09:00:00" 300 0.6 0 0; mkssd "$START" 96 "${BASE/media_errors=7/media_errors=8}"
STABILITY_COLOR=always STABILITY_FROM="$START" "$here/stability_report.sh" conclusion --to "2026-12-18 08:00:00" > "$T/rep" 2>&1
ESC=$(printf '\033')
ok "report/ssd: on a terminal the line is red (escape code), and not the other lines" 'grep -q "${ESC}\[31m.*硬盘在恶化" "$T/rep" && ! grep -q "${ESC}\[31m.*可用内存" "$T/rep"'
STABILITY_FROM="$START" "$here/stability_report.sh" conclusion --to "2026-12-18 08:00:00" > "$T/rep" 2>&1
ok "report/ssd: into a file or a mail there is no escape code, the line starts with the red mark" '! grep -q "$ESC" "$T/rep" && grep -q "^【红】" "$T/rep"'
reset; mkhealth "$START" 96 "" "100" "4000"; mkorders "2026-12-14 09:00:00" 300 0.6 0 0; mkssd "$START" 90 "$BASE"; mkssd "2026-12-18 03:00:00" 5 "${BASE/unsafe_shutdowns=46/unsafe_shutdowns=48}"
code=$(report conclusion --to "2026-12-18 08:00:00")
ok "report/ssd: an unsafe shutdown is a note ('the server lost power', 46 -> 48), not a failed criterion; exit 0" '[ "$code" = 0 ] && grep -q "发生过意外断电" "$T/rep" && grep -q "46.*48" "$T/rep" && ! grep -q "硬盘在恶化" "$T/rep"'
reset; mkhealth "$START" 96 "" "100" "4000"; mkorders "2026-12-14 09:00:00" 300 0.6 0 0
code=$(report conclusion --to "2026-12-18 08:00:00")
ok "report/ssd: a log from before these fields -> a note that there is no record, never a failure and not a reason for 'not enough data'" '[ "$code" = 0 ] && grep -q "硬盘.*没有.*记录" "$T/rep"'
reset; mkhealth "$START" 96 "" "100" "4000"; mkorders "2026-12-14 09:00:00" 300 0.6 0 0; mkssd "$START" 96 "${BASE/media_errors=7/media_errors=9}"
sed -i '/^SSD_BASELINE_/d' "$T/conf"
code=$(report conclusion --to "2026-12-18 08:00:00")
ok "report/ssd: no baseline in the conf -> the drive is not judged" '[ "$code" = 0 ] && ! grep -q "硬盘在恶化" "$T/rep"'
sed -i 's/^SSD_DEVICE=.*/&\nSSD_BASELINE_MEDIA_ERRORS=7\nSSD_BASELINE_SPARE=75\nSSD_BASELINE_UNSAFE=46/' "$T/conf"

# an hour without a single order (the night): grep finds nothing, and with `set -e -o pipefail` that stopped the whole run of the hour
# (found 2026-11-21, with the lan tests): no block in the log and no check at all
reset; now_stamp; meminfo 600 100; unset FAKE_NGINX_LOG; "$here/health.sh" record > "$T/out" 2>&1; "$here/health.sh" record > "$T/out" 2>&1
ok "health: an hour without any order still writes its block (count=0) and runs the checks (the memory alert is mailed)" \
	'grep -q "orders_last_hour: count=0" "$T"/log/health-*.log && grep -q "Subject:.*内存" "$T/mail"'

# ------------------------------------------------------------------ the address of the server and LAN_IP of the .env
# The ports 80 and 8081 are published on LAN_IP only: when the DHCP gives the server another address, the devices cannot connect (and after a
# reboot Docker cannot even start the web container). One reading that differs is the alert, no second reading is waited for.
lan_env() { echo "LAN_IP=$1" > "$T/compose/.env"; }
reset; now_stamp; lan_env 192.168.50.10; "$here/health.sh" record > "$T/out" 2>&1
ok "lan: the address of the card is LAN_IP -> no mail, the log says ok" '! grep -q "地址" "$T/mail" && grep -q "^lan: state=ok lan_ip=192.168.50.10" "$T"/log/health-*.log'
reset; now_stamp; lan_env 192.168.50.10; FAKE_LAN=192.168.50.77 "$here/health.sh" record > "$T/out" 2>&1
ok "lan: another address -> a mail at the first reading, with the address of the .env and the address now" \
	'[ "$(grep -c "^Subject:" "$T/mail")" = 1 ] && grep -q "Subject:.*地址" "$T/mail" && grep -q "192.168.50.10" "$T/mail" && grep -q "192.168.50.77" "$T/mail" && grep -q "LAN_IP" "$T/mail"'
ok "lan: the log says changed, with both addresses" 'grep -q "^lan: state=changed lan_ip=192.168.50.10 now=.*192.168.50.77" "$T"/log/health-*.log'
FAKE_LAN=192.168.50.77 "$here/health.sh" record > "$T/out" 2>&1
ok "lan: the same state is mailed once" '[ "$(grep -c "^Subject:.*地址" "$T/mail")" = 1 ]'
reset; now_stamp; lan_env 192.168.50.10; FAKE_LAN=none "$here/health.sh" record > "$T/out" 2>&1
ok "lan: the card has no address at all -> changed too (a cable out is a reason for a mail as well)" 'grep -q "Subject:.*地址" "$T/mail" && grep -q "^lan: state=changed" "$T"/log/health-*.log'
reset; now_stamp; lan_env 192.168.50.10; FAKE_LAN=192.168.50.77 "$here/health.sh" record > "$T/out" 2>&1; "$here/health.sh" record > "$T/out" 2>&1
ok "lan: the address is back -> the log says ok again, no second mail for the recovery" '[ "$(grep -c "^Subject:.*地址" "$T/mail")" = 1 ] && [ "$(grep -c "^lan: state=ok" "$T"/log/health-*.log)" = 1 ]'
FAKE_LAN=192.168.50.99 "$here/health.sh" record > "$T/out" 2>&1
ok "lan: a change after a recovery is a new mail (the state was cleared)" '[ "$(grep -c "^Subject:.*地址" "$T/mail")" = 2 ]'
reset; now_stamp; rm -f "$T/compose/.env"; FAKE_LAN=192.168.50.77 "$here/health.sh" record > "$T/out" 2>&1
ok "lan: no .env (not deployed yet) -> not judged, no mail, the log says so" '! grep -q "地址" "$T/mail" && grep -q "^lan: state=unknown" "$T"/log/health-*.log'
reset; now_stamp; lan_env ""; FAKE_LAN=192.168.50.77 "$here/health.sh" record > "$T/out" 2>&1
ok "lan: a .env without a LAN_IP -> not judged either" '! grep -q "地址" "$T/mail" && grep -q "^lan: state=unknown" "$T"/log/health-*.log'
reset; now_stamp; lan_env 192.168.50.10; meminfo 600 100; FAKE_LAN=192.168.50.77 "$here/health.sh" record > "$T/out" 2>&1; FAKE_LAN=192.168.50.77 "$here/health.sh" record > "$T/out" 2>&1
ok "lan: a changed address and a low memory are both mailed" 'grep -q "Subject:.*地址" "$T/mail" && grep -q "Subject:.*内存" "$T/mail"'
reset; now_stamp; lan_env 192.168.50.10; FAKE_LAN=192.168.50.77 "$here/health.sh" daily > "$T/out" 2>&1
ok "lan/daily: the morning mail says whether the address is LAN_IP" 'grep -q "地址" "$T/mail" && grep -q "192.168.50.10" "$T/mail"'
rm -f "$T/compose/.env"

mklan() { # start, hours, "state=ok lan_ip=... now=..." (written after the block of each hour)
	local start=$1 hours=$2 fields=$3 h t
	for h in $(seq 0 "$hours"); do
		t=$(addsec "$start" $((h * 3600)))
		echo "lan: $fields" >> "$T/log/health-${t%% *}.log"
	done
}
reset; mkhealth "$START" 96 "" "100" "4000"; mkorders "2026-12-14 09:00:00" 300 0.6 0 0; mklan "$START" 96 "state=ok lan_ip=192.168.50.10 now=192.168.50.10"
code=$(report conclusion --to "2026-12-18 08:00:00")
ok "report/lan: the address was LAN_IP all the time -> listed, passes" '[ "$code" = 0 ] && grep -q "服务器地址" "$T/rep" && grep -q "合格" "$T/rep" && ! grep -q "地址变" "$T/rep"'
reset; mkhealth "$START" 96 "" "100" "4000"; mkorders "2026-12-14 09:00:00" 300 0.6 0 0; mklan "$START" 90 "state=ok lan_ip=192.168.50.10 now=192.168.50.10"; mklan "2026-12-18 03:00:00" 2 "state=changed lan_ip=192.168.50.10 now=192.168.50.77"
code=$(report conclusion --to "2026-12-18 08:00:00")
ok "report/lan: the address changed in the period -> not passed, exit 1, red mark, how many readings" '[ "$code" = 1 ] && grep -q "【红】.*服务器地址和 LAN_IP 不一致" "$T/rep" && grep -q "3 次" "$T/rep"'
reset; mkhealth "$START" 96 "" "100" "4000"; mkorders "2026-12-14 09:00:00" 300 0.6 0 0; mklan "$START" 96 "state=unknown lan_ip= now="
code=$(report conclusion --to "2026-12-18 08:00:00")
ok "report/lan: readings that are 'unknown' -> not judged, no failure, no reason for 'not enough data'" '[ "$code" = 0 ] && ! grep -q "服务器地址和 LAN_IP 不一致" "$T/rep"'
reset; mkhealth "$START" 96 "" "100" "4000"; mkorders "2026-12-14 09:00:00" 300 0.6 0 0
code=$(report conclusion --to "2026-12-18 08:00:00")
ok "report/lan: a log from before this check -> not judged, exit 0" '[ "$code" = 0 ] && ! grep -q "服务器地址和 LAN_IP 不一致" "$T/rep"'

# ------------------------------------------------------------------ https behind the proxy (Secure cookies)
# Reads the two files only (comment lines left out). What nginx and gunicorn really do is checked on a server.
backend_block() { awk '/^  backend:[[:space:]]*$/ {f = 1; next} f && /^  [^ #]/ {f = 0} f' "$here/compose.ury.yaml" | grep -v '^[[:space:]]*#'; }
webserver_block() { awk '/location @webserver/ {f = 1} f {print} f && /^\t}/ {exit}' "$here/nginx-template.conf" | grep -v '^[[:space:]]*#'; }
ok "https: the backend trusts the proxy's X-Forwarded-Proto (without it the cookies have no Secure flag)" \
	'backend_block | grep -qE "^      FORWARDED_ALLOW_IPS: \"\*\"[[:space:]]*$"'
ok "https: the backend takes no SCRIPT_NAME-like header from the proxy (it would cut the front off the path)" \
	'backend_block | grep -qE "^      GUNICORN_CMD_ARGS: \"--forwarder-headers=\"[[:space:]]*$"'
ok "https: GUNICORN_CMD_ARGS is written once in the whole file (a second one would replace it)" \
	'[ "$(grep -v "^[[:space:]]*#" "$here/compose.ury.yaml" | grep -c GUNICORN_CMD_ARGS)" = 1 ]'
ok "https: the backend publishes no port (\"*\" above relies on it)" '[ -n "$(backend_block)" ] && ! backend_block | grep -qE "^    (ports|network_mode):"'
ok "https: nginx passes X-Forwarded-Proto to the backend" 'webserver_block | grep -qF "proxy_set_header X-Forwarded-Proto \$proxy_x_forwarded_proto;"'
ok "https: nginx removes the client's X-Forwarded-Ssl" 'webserver_block | grep -qF "proxy_set_header X-Forwarded-Ssl \"\";"'
ok "https: nginx removes the client's X-Forwarded-Protocol" 'webserver_block | grep -qF "proxy_set_header X-Forwarded-Protocol \"\";"'

# ------------------------------------------------------------------ realtime behind the proxy (Origin)
# Reads the template and the document only. What nginx really sends is checked on a server (server-setup.md 4.1).
active() { grep -v '^[[:space:]]*#' "$here/nginx-template.conf"; }
# the entries of the map, one per line, spaces made single
origin_map() { active | awk '$1 == "map" && $2 == "$http_origin" && $3 == "$ury_socket_origin" {f = 1; next} f && /^}/ {exit} f && NF {$1 = $1; print}'; }
socket_block() { active | awk '$1 == "location" && $2 == "/socket.io" {f = 1} f {print} f && /^\t}/ {exit}'; }
# the rule of server-setup.md 5.3 that lists what the public host name lets through
public_rule() { awk '/^\*\*① / {f = 1} /^\*\*② / {f = 0} f && /^    / {print}' "$here/../docs/deploy/server-setup.md"; }
ok "realtime: a browser's Origin is passed as it is" 'origin_map | grep -qxF "default \$http_origin;"'
ok "realtime: without an Origin it is made from the address of the request" \
	'origin_map | grep -qxF "\"\" \$proxy_x_forwarded_proto://\$http_host;"'
ok "realtime: nothing else takes the place of an Origin, so one of another site arrives as it is (and is refused)" \
	'[ "$(origin_map | wc -l)" = 2 ] && [ "$(socket_block | grep -c "proxy_set_header Origin ")" = 1 ] && socket_block | grep -qF "proxy_set_header Origin \$ury_socket_origin;"'
ok "realtime: the realtime server gets the Host the Origin is compared with" 'socket_block | grep -qF "proxy_set_header Host \$host;"'
ok "realtime: the rule of the public host name does not let /socket.io through (server-setup.md 5.3)" \
	'public_rule | grep -qF "http.request.uri.path" && ! public_rule | grep -qi "socket"'
ok "public entrance: nginx takes its mark off the requests of the shop's entrances (the name in ury/public_entrance.py)" \
	'name=$(sed -n "s/^ENTRANCE_HEADER = \"\(.*\)\"$/\1/p" "$here/../ury/public_entrance.py"); [ -n "$name" ] && webserver_block | grep -qF "proxy_set_header $name \"\";"'

# ------------------------------------------------------------------ the public entrance (server-setup.md 4.2)
# Reads the files only. What nginx really does with them is checked on a server.
public_block() { active | awk '/^server [{]/ {f = 1; b = ""} f {b = b $0 "\n"} f && /^}/ {if (b ~ /listen 8082;/) printf "%s", b; f = 0}'; }
location_of() { public_block | awk -v want="$1" '$1 == "location" {f = index($0, "location " want " {") > 0} f {print} f && /^\t}/ {f = 0}'; }
compose_lines() { grep -v '^[[:space:]]*#' "$here/compose.ury.yaml"; }
frontend_block() { awk '/^  frontend:[[:space:]]*$/ {f = 1; next} f && /^  [^ #]/ {f = 0} f' "$here/compose.ury.yaml" | grep -v '^[[:space:]]*#'; }
ok "public entrance: nginx has its own server block on 8082" '[ -n "$(public_block)" ]'
ok "public entrance: what goes to the backend from it carries the mark (one proxy_pass, to the backend)" \
	'[ "$(public_block | grep -c "proxy_pass ")" = 1 ] && public_block | grep -qF "proxy_pass http://backend-server;" && location_of / | grep -qF "proxy_set_header X-Ury-Entrance \"public\";"'
ok "public entrance: nginx removes the client's other https headers here too" \
	'location_of / | grep -qF "proxy_set_header X-Forwarded-Ssl \"\";" && location_of / | grep -qF "proxy_set_header X-Forwarded-Protocol \"\";"'
ok "public entrance: no realtime and no protected files" \
	'location_of /socket.io | grep -qF "return 404;" && location_of /protected/ | grep -qF "return 404;"'
ok "public entrance: of the files nginx hands out itself, only the page's built files and pictures" \
	'[ "$(public_block | grep -c "try_files ")" = 2 ] && location_of /assets/ | grep -qF "return 404;" && location_of /files/ | grep -qF "return 404;" && public_block | grep -qF "location /assets/ury/order/assets/ {" && public_block | grep -qF "(png|jpe?g|gif|webp)$ {"'
ok "public entrance: 8082 is published once, on this machine only, by the entrance of the site in service" \
	'[ "$(compose_lines | grep -c ":8082")" = 1 ] && frontend_block | grep -qxF "      - \"127.0.0.1:8082:8082\""'
ok "public entrance: the backend loads ury.public_gate in place of frappe.app, and does not start otherwise" \
	'backend_block | grep -qF "ury.public_gate:application/" && backend_block | grep -qF "grep -q" && backend_block | grep -qF "exec bash /tmp/ury-start.sh"'
reset; now_stamp; "$here/health.sh" record > "$T/out" 2>&1
ok "health/public: the check request is not answered -> no mail, the log says it" \
	'grep -q "^public: code=404 answered=0" "$T"/log/health-*.log && ! grep -q "公开入口" "$T/mail"'
reset; now_stamp; FAKE_PUBLIC_BODY='{"message":"pong"}' FAKE_PUBLIC_CODE=200 "$here/health.sh" record > "$T/out" 2>&1
ok "health/public: the check request is answered -> a mail at the first reading" 'grep -q "^Subject:.*公开入口的限制没有生效" "$T/mail"'
reset; now_stamp; FAKE_PUBLIC_CODE=000 "$here/health.sh" record > "$T/out" 2>&1
ok "health/public: nothing answers on the port -> a mail" 'grep -q "^Subject:.*公开入口连不上" "$T/mail"'
reset; now_stamp; { cat "$T/conf"; echo 'CHECK_PUBLIC=0'; } > "$T/conf-no-public"; URY_DEPLOY_CONF="$T/conf-no-public" FAKE_PUBLIC_CODE=000 "$here/health.sh" record > "$T/out" 2>&1
ok "health/public: CHECK_PUBLIC=0 -> not asked, no mail" '! grep -q "公开入口" "$T/mail" && ! grep -q "^public:" "$T"/log/health-*.log'

echo; [ $fails = 0 ] && echo "ALL PASSED" || { echo "$fails FAILED"; exit 1; }

# 服务器的日常运行（部署步骤 2）：备份、监控、更新、最小配置的验证、切换

状态：2026-11-16 写。脚本在 `deploy/`，逻辑用替身测过（`deploy/test.sh`，20 项）；**在真实服务器上都还没跑过**。标记的意思和 `server-setup.md` 一样：【已读代码】【已测逻辑】【待服务器】【估计】。

前提：`server-setup.md` 做完（服务器、镜像、站点、nginx、Tunnel）。

---

## 1. 脚本的共同设置【待服务器】

    sudo mkdir -p /etc/ury /var/backups/ury /var/log/ury
    sudo cp /opt/ury/app/deploy/ury-deploy.conf.example /etc/ury/deploy.conf
    sudo chmod 600 /etc/ury/deploy.conf && sudo nano /etc/ury/deploy.conf     # 站点名、邮箱、R2 的桶名

`/etc/ury/deploy.conf` 里没有密码，但有邮箱和站点名，一样不进仓库。

### 1.1 邮件（msmtp）

服务器自己不收发邮件，只是用一个现成邮箱的 SMTP 发通知。**你要准备**：一个发信用的邮箱和它的"应用专用密码"（例如 Gmail：账号 → 安全性 → 两步验证 → 应用专用密码；建议专门开一个邮箱给服务器用，不用你自己的主邮箱）。

`/etc/msmtprc`（`sudo chmod 600`，所有者 root）：

    defaults
    auth on
    tls on
    tls_trust_file /etc/ssl/certs/ca-certificates.crt
    account default
    host smtp.gmail.com
    port 587
    from <发信邮箱>
    user <发信邮箱>
    password <应用专用密码>

**其他 SMTP 服务（不是 Gmail）的写法**（占位符，真实值只在服务器终端的 nano 里输入）。按服务商给的端口二选一：

587 端口（STARTTLS）：

    defaults
    auth on
    tls on
    tls_trust_file /etc/ssl/certs/ca-certificates.crt
    account default
    host <SMTP主机>
    port 587
    from <发信邮箱>
    user <SMTP账号>               # 有的服务商是完整邮箱，有的是单独的用户名，按服务商的说明
    password <SMTP密码或应用专用密码>

465 端口（SSL/TLS，直接加密）：与上面相同，只有两处不同：`port 465`，并在 `tls on` 下面加一行 `tls_starttls off`。

    defaults
    auth on
    tls on
    tls_starttls off
    tls_trust_file /etc/ssl/certs/ca-certificates.crt
    account default
    host <SMTP主机>
    port 465
    from <发信邮箱>
    user <SMTP账号>
    password <SMTP密码或应用专用密码>

（Gmail 的 `user` 是完整邮箱，密码必须是「应用专用密码」，要先开两步验证；其他服务商的发信邮箱、账号和密码要求以服务商的说明为准。**`tls_starttls off` 对 465 端口是 msmtp 的写法（我读文档得知，没有在这台服务器上试过），我没有核对过任何一家的具体设置。**）

测试：`printf 'Subject: test\n\nhello\n' | sudo msmtp <你的邮箱>`，收到才算好。

### 1.2 定时任务

`sudo crontab -e`（root；时间是日本时间，1.1 节的时区已设）。三个任务的屏幕输出和报错都写进 `/var/log/ury/cron.log`（脚本不清理它）；`record` 的状态记录在 `/var/log/ury/health-<日期>.log`。逐步的核对在 `server-setup.md` 8.13 第 12～15 步。

    # cron 默认的 PATH 里没有 sbin，smartctl 装在 /usr/sbin
    PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
    # 每小时记录一次健康状况，超过阈值发邮件
    5 * * * *   /opt/ury/app/deploy/health.sh record >> /var/log/ury/cron.log 2>&1
    # 每天 03:30 备份（闭店后）
    30 3 * * *  /opt/ury/app/deploy/backup.sh >> /var/log/ury/cron.log 2>&1
    # 每天 08:00 一封日报（没事也发）
    0 8 * * *   /opt/ury/app/deploy/health.sh daily >> /var/log/ury/cron.log 2>&1

**预期（装好并跑过一次以后看）：** `health-<日期>.log` 里由 cron 写的那一段，`ssd:` 行要有数字（寿命、写入量，`health=PASSED`）；没有数字（`?`）而手工运行 `health.sh record` 时有，说明 cron 环境缺 `smartctl`。缺了它，硬盘告警不会触发，也没有任何提示。**加了 `PATH` 行后已实测能读到（2026-11-25）；不加会读不到仍是推断。**

---

## 2. 备份

### 2.1 做什么【已测逻辑】

`deploy/backup.sh`，每天 03:30，对 `SITES` 里的每个站点：

1. `bench backup`：数据库备份 + 站点配置备份（里面有 `encryption_key`；**有了加密内容之后才有**：新建的站点一开始没有，Frappe 在第一次保存密码类型的值时才生成，见 `server-setup.md` 3.4。库里有加密内容却没有它就是异常）。**两个文件是一套**，缺了配置备份，库里的加密值（二维码密钥）解不开。
2. 把这一套打成一个包，用**密码管理器里的备份密码**加密（AES-256，`openssl`）。
3. **马上解密验证一次**：解得开、里面正好两个文件，才算成功。
4. 留在服务器 `/var/backups/ury/<站点>/`（14 天），并复制到 **Cloudflare R2**（90 天）。**未加密的文件不离开服务器**。
5. 清理：本机和 R2 上过期的；容器里 `bench backup` 留下的未加密文件只留 3 天。
6. 任何一步失败 → 邮件「备份失败」，写明哪个站点；一个站点失败不影响另一个。全部成功才更新"最近一次成功"的时间，监控看它。

不备份的：上传的文件（商品图片）。图片在数据包的 `images/` 里有原件；以后店里在 Desk 上传了别的文件再加进来。

### 2.2 准备 R2 和备份密码（你做一次）【待服务器】

1. **备份密码**：在你自己的电脑上生成（`openssl rand -base64 32`），存进**密码管理器**，条目名「三友寿司 备份加密密码」。**丢了它，R2 上的备份全部打不开。** 然后放到服务器：

       sudo install -m 600 /dev/null /etc/ury/backup-passphrase && sudo nano /etc/ury/backup-passphrase    # 粘贴，只有一行

   （无人值守的备份必须能读到它，所以服务器上有一份；服务器被偷时，小偷同时拿到了数据和密码，这一层保护的是 **R2 上的那一份**。）
2. **R2**：Cloudflare 控制台 → R2 → 新建桶 `ury-backup`（**单数**；2026-11-23 演练时实际建的名字，此前文档写成了 `ury-backups`；地区选亚太）；R2 → Manage API Tokens → 新建**账户 API 令牌**，权限 **Object Read & Write，只限这个桶**；记下 Access Key ID、Secret Access Key 和**账户 ID**（R2 概览页「Account Details」里的 **32 位十六进制串，不是邮箱**；用邮箱拼 endpoint 会得到 curl 的 SSL 握手失败），S3 端点是 `https://<账户ID>.r2.cloudflarestorage.com`。免费额度 10 GB / 月【以 Cloudflare 的页面为准】；一套备份估计几 MB 到几十 MB【估计】。
3. **rclone**（root 用）：remote 名字 `r2`，类型 `s3`，provider `Cloudflare`。配置在 `/root/.config/rclone/rclone.conf`（600）。**密钥不要写在命令行或用有回显的问答**：先 `sudo install -m 600 /dev/null /root/.config/rclone/rclone.conf`，再 `sudo nano` 粘贴下面的内容（`<…>` 用密码管理器里的值），存盘后 `clear; tmux clear-history`：

       [r2]
       type = s3
       provider = Cloudflare
       access_key_id = <访问密钥ID>
       secret_access_key = <机密访问密钥>
       endpoint = https://<账户ID>.r2.cloudflarestorage.com
       region = auto
       acl = private
       no_check_bucket = true

   **已验证（演练服务器，rclone v1.60.1，2026-11-23）：** 认 `provider = Cloudflare`；我们用的是上面这几项（`region = auto`、`acl = private`、`no_check_bucket = true`），成功了；**没有逐项去掉验证过是否都必需**；上传、列出、下载（内容比对一致）、删除都成功，说明「Object Read & Write」包含删除。测试用 `sudo rclone ls r2:ury-backup`。**不要用 `rclone lsd r2:`**：它列账户下所有桶，按令牌只对单个桶有权限推断不适用，**这条没有运行过，没有验证**。不要运行 `rclone config show`（会把密钥打在屏幕上）。
4. 用 root 的 rclone（`sudo rclone …`）下载到 `/tmp` 的文件属于 root，`/tmp` 有 sticky 位，普通用户 `rm` 会被拒（Operation not permitted），要 `sudo rm`（已遇到）。

### 2.3 第一次手工跑【待服务器】

    sudo /opt/ury/app/deploy/backup.sh && cat /var/backups/ury/last-success
    sudo ls -l /var/backups/ury/*/ && sudo rclone ls r2:ury-backup

### 2.4 还原（12/8 还原演练；真出事时也是这几步）【已读代码：命令；待服务器】

演练做法：**还原到一个新建的临时站点**，不动在用的站点。

    # 1. 取一套备份（本机的，或从 R2：rclone copy r2:ury-backup/<站点>/<文件> .）并解密
    openssl enc -d -aes-256-cbc -pbkdf2 -iter 600000 -pass file:/etc/ury/backup-passphrase \
        -in <时间>-<站点>.tar.enc | tar -x          # 得到 …-database.sql.gz 和 …-site_config_backup.json
    # 2. 建临时站点，把备份还原进去
    dc exec backend bench new-site restore-test.smst.internal --db-root-username root --mariadb-user-host-login-scope='%'
    docker cp <…-database.sql.gz> "$(dc ps -q backend)":/tmp/
    dc exec backend bench --site restore-test.smst.internal --force restore /tmp/<…-database.sql.gz> --db-root-username root
    # 3. 把原站点的 encryption_key 放进临时站点（从 …-site_config_backup.json 里取）
    dc exec backend bench --site restore-test.smst.internal set-config encryption_key '<备份里的值>'
    dc exec backend bench --site restore-test.smst.internal migrate

**确认**（缺一项，备份就不算可用）：① 把 `STAGING_SITE` 暂时指到它，`http://ury.lan:8081` 能登录、菜单和账号在；② `deploy_check` 的 `encryption key` 和 `self ordering profile` 没有 FAIL（密钥解得开，**已贴的二维码仍然有效**）；③ 用**密码管理器里**的备份密码（不是服务器上那份）在另一台电脑上解开一次 R2 上的文件。做完 `bench drop-site restore-test.smst.internal`（要先和你确认），把 `STAGING_SITE` 改回去。

**演练时遇到的注意点（2026-11-24，`drill.localhost` 上用 `restore-test.localhost` 做了一遍，记录见 `server-setup.md` 8.11）：**

- **密码一律在提示符处输入，命令行里不写 `--db-root-password`、`--admin-password`**（上面的命令已按这个改）。`new-site` 和 `restore` 都会问 MariaDB root 密码；**它就是 `/opt/ury/frappe_docker/.env` 里 `DB_PASSWORD=` 后面的那一串**（`server-setup.md` 2.5），**粘贴时不要带 `DB_PASSWORD=` 前缀**，容易复制错。`new-site` 还会问 Administrator 密码，临时站点想一个临时的即可。
- **恢复后调度器是关的**：`new-site` 和 `restore` 之后站点的调度器是关闭的，`deploy_check` 会多一条 FAIL「scheduler and jobs」。**我们推断 `restore` 不会自己重新打开，要手动 `bench --site <站点> enable-scheduler`，这一点没有验证**；真出事时恢复正式站点，要核对调度器是开的（不开，定时任务、备份的自动清理都不会跑）。临时站点不用开。
- **`deploy_check` 预期的差异**（`drill` 对比恢复站点）：只有两处：恢复站点多一条 FAIL「scheduler and jobs」（上一条的原因），多一条 WARN「backups: no backup file in the last 24 hours」（这个站点自己没有备份，正常）。其余检查项（含 `self ordering profile`、`realtime configuration`）一致。
- **`drop-site` 会先自动做一次备份，并把站点文件夹移到容器里的 `/home/frappe/frappe-bench/archived/sites/`**，里面有**明文的数据库导出**。演练完要删，用 `dc exec -u root backend rm -r <归档目录>`（先 `ls` 看清是哪个目录，**不要删到别的站点的归档**）。
- **看备份目录要 `sudo`**：`/var/backups/ury/<站点>/` 属于 root，权限 700，`sudo ls -l /var/backups/ury/<站点>/`。
- **R2 上传时会看到一次 `NotImplemented`（HTTP 501），rclone 自动重试第二次成功**，日志里会有 ERROR 行，但 `backup.sh` 的退出码是 0、`last-success` 照常更新（原因未明，见 `server-setup.md` 8.10 和 8.11）。**所以不能用日志里有没有 ERROR 来判断备份是否失败，要看 `backup.sh` 的退出码和 `last-success`**。`health.sh` 现在就是按 `last-success` 的时间判断的（读代码），不要改成查日志；2026-11-26 已核对：501 重试成功的这次备份之后，没有收到失败邮件（见 `server-setup.md` 8.13 第 17 步）。

---

## 3. 监控【已测逻辑】

`deploy/health.sh`：

**每小时（`record`）** 在 `/var/log/ury/health-<日期>.log` 里记一段（内存、交换区、负载、磁盘占用、SSD 的寿命和累计写入量、下单耗时、各容器内存），保留 7 天：

    == 2026-12-14 19:05:01 available_mb=3120 swap_used_mb=40 load=0.82 0.64 0.51 disk_percent=4
    ssd: used_percent=3 written=632_GB health=PASSED critical_warning=0x00 spare=75 spare_threshold=50 media_errors=7 unsafe_shutdowns=46 power_on_hours=15216
    orders_last_hour: count=38 slow=0 p95=0.412s max=1.203s
      frappe_docker-backend-1 612MiB / 1.758GiB
      frappe_docker-db-1 1.102GiB / 1.758GiB
      ...

并检查，超过就发邮件（同一种提醒 6 小时内只发一次）：

| 检查 | 默认阈值（`/etc/ury/deploy.conf`） | 邮件标题 |
|---|---|---|
| 可用内存 | 低于 1000 MB | 内存不足 |
| 交换区已用 | 超过 1000 MB | 交换区使用过多 |
| 磁盘 | 超过 80% | 磁盘空间不足 |
| 最近一次成功的备份 | 超过 26 小时 | 备份过期 |
| 容器 | 有不在运行的（`configurator` 除外，它只跑一次） | 有服务没有在运行 |
| Tunnel | `cloudflared`（系统服务）不在运行，没装也算。**只有** `/etc/ury/deploy.conf` 里写了 `CHECK_TUNNEL=0` 才不检查（不写或写别的值都检查；只用于建好 Tunnel 之前，见表下） | Tunnel 不在线 |
| **服务器的地址**（`.env` 的 `LAN_IP` 与网卡的实际地址） | 不一致（网卡没有这个地址，包括网线拔了），**第一次读到就发**，同一个状态发一次，恢复后再变会再发 | 服务器的地址变了（原因和对策：`server-setup.md` 1.1） |
| SSD 寿命已用（`smartctl` 的 `Percentage Used`；SATA 的 SSD 取"剩余寿命"属性换算） | 超过 80% | SSD 寿命将尽 |
| SSD 自检（`smartctl -H`） | 不是 `PASSED` | SSD 自检不通过 |
| **硬盘读数**（NVMe 的 Integrity Errors、Available Spare、Critical Warning） | **比基线差就报，第一次读到就发**（不等第二次）；同一个值只发一次，更坏再发 | 硬盘在恶化，需要换盘 |
| **意外断电**（Unsafe Shutdowns） | 比基线大，每增加一次发一次；**通知邮箱还没设好（`MAIL_TO` 为空或示例地址）时只写进记录和报告，不发邮件** | 服务器发生过意外断电 |

**做断电或强制关机的测试时：** **强行关机**会让意外断电次数加 1：长按电源键、拔电源线并取下电池、真停电（笔记本装着电池时，停电后要到电池用尽、机器断掉才算）。**先 `sudo poweroff` 再开机不加。**（以上是**推断**，没有在这块硬盘上逐次核对。）启动引导失败时在 GRUB 命令行输入 `reboot`，也会让次数增加（见 `server-setup.md` 8.5）。打印机稳定性测试里如果「断服务器的电」是指 `poweroff` 后再开，**不计数**；如果是直接拔电源线（没有电池或电池已用尽）或长按电源键，**就计数**。只给打印机断电，不会改变这个次数（它读的是服务器的硬盘）。次数增加会触发「服务器发生过意外断电」邮件（`MAIL_TO` 已设好时）：健康检查下一次运行时发，两次检查之间增加了几次，合在一封里（写从多少增加到多少）。**收到时先对一下是不是自己刚做过上面会计数的测试**，对不上再查电源、UPS 和插头。

**`CHECK_TUNNEL=0`（2026-11-24 加）**：只在正式的 Tunnel 建好之前用（计划 12/10～12/11）。示例配置里**默认没有这一项**。写了它，每日报告里会多一行「Tunnel 检查：已关闭」；**建好 Tunnel 后删掉这一行**（`launch-plan.md` 第 33 项）。`daily` 本身不检查 Tunnel，所以日报里没有这一行只说明开关是开着的，不说明 Tunnel 在运行。

**什么时候要连续几次**：只会变坏的（硬盘读数、意外断电）、不能等的（服务停了、磁盘满、备份过期）**第一次读到就报**；会波动的（内存、交换区）要**连续 `ALERT_CONSECUTIVE` 次（默认 2 次，检查是每小时一次）都超标**才报，中间有一次正常就重新数。温度**不做告警**（这台机器的传感器读数不可信）。

**每天 08:00（`daily`）** 一封日报：现在的内存、交换区、磁盘、备份多久之前、有没有停掉的服务、昨天可用内存最低的那一小时、`deploy_check` 的 FAIL 行。**没事也发**：哪天早上**没收到**，就是服务器或它的邮件出了问题，这是唯一能发现"整台机器死了"的办法（它自己发不出求救）。

scheduler 是否在跑、Error Log、未执行的补丁，都由 `deploy_check` 查（它已有 `scheduler and jobs`、`error log`、`patches and doctypes` 等项），日报里带它的结果。

### 3.1 硬盘（NVMe）基线和换盘（2026-11-21）

**基线**（日本时间 11/21，服务器笔记本的硬盘，LITEON CL1-3D256-Q11 256GB）：

| 项 | 值 |
|---|---|
| Critical Warning | 0x00 |
| Percentage Used | 4% |
| Available Spare / 阈值 | 75% / 50% |
| Media and Data Integrity Errors | 7 |
| Error Information Log | 0 条 |
| Short 自测 | 两次都没有错误 |
| Unsafe Shutdowns | 46 |
| Power On Hours / Power Cycles | 15,216 / 892 |
| Data Units Written / Read | 19.5 TB / 41.5 TB |
| Controller Busy Time | 78,066 |
| 温度 | 读数 13℃，**传感器读数不可信**（不据此判断） |

基线值写在服务器的 `/etc/ury/deploy.conf`（`SSD_BASELINE_*`）；`health.sh` 每小时比，`stability_report.sh` 在报告里比。**2026-11-25 服务器上的 `SSD_BASELINE_UNSAFE` 已改为 63**（上表是 11/21 的读数；原因见 `server-setup.md` 8.13 的记录）。

**检查时间点**：**12/1** 和 **12/8** 各手工看一次（`sudo smartctl -a /dev/nvme0`，把输出和上面的基线对一遍），再跑一次 `stability_report.sh preliminary`。之后每小时自动比。

**换盘的触发条件**（任意一条）：Integrity Errors 比 7 大；Available Spare 比 75% 小或到了阈值 50%；Critical Warning 不是 0x00；Percentage Used 超过 80%；自检不通过。意外断电（Unsafe Shutdowns 增加）**不是**换盘的理由，是要查电源、UPS。

**换盘的大致步骤**（不是克隆：要重装系统和 Docker，所以**最晚 12/8 前决定**，要来得及买盘；笔记本的 M.2 插槽规格先确认）：

1. 做一次备份并确认到了 R2（`backup.sh`，第 2 节），在另一台电脑上能解开（2.4 的验收 ③）。
2. 装新盘，按 `server-setup.md` 第 1 节装 Ubuntu 和 Docker（第 1.0～1.5 节）。
3. 取代码、构建镜像（第 2 节）；起服务、建站点的壳（第 3 节）。
4. 从 R2 恢复到正式站点（2.4，这次是真的恢复，不是临时站点）。
5. 跑 `deploy_check`，确认能登录、菜单和账号在、二维码仍有效。
6. 更新 `/etc/ury/deploy.conf` 里的基线（新盘的读数，写上日期），重跑第 6 节的自检。

**最晚 12/8 前**：在新的 NVMe 固态盘上按 `server-setup.md` 重装系统，再从 Cloudflare R2 备份恢复，作为备份和重装文档的真实演练；**换盘与否由店主在 12/8 前根据检查结果和这次演练决定**。

**例行事项**：每月一次，闭店后装需要重启的系统更新并重启（`sudo apt update && sudo apt upgrade && sudo reboot`），然后做 `server-setup.md` 第 6 节的自检。

---

## 4. 更新（放新版本）

**只在闭店后做。** 顺序是 `launch-plan.md` 2.7 定的：代码不能比数据库新，所以更新期间站点在维护模式。

    # 1. 开发电脑：打标签并推送（server-setup.md 2.2）
    # 2. 服务器：按 server-setup.md 2.3～2.4 构建新镜像 ury:<新标签>（先 `dc stop` 腾内存也可以，反正已闭店）
    # 3. 服务器：
    sudo /opt/ury/app/deploy/update.sh <新标签>

`update.sh` 做的事【已读代码：每条命令；待服务器：整体】：问你确认（已闭店、没有进行中的订单、已交班）→ **备份**（上面的 `backup.sh`）→ 所有站点开维护模式 → `.env` 的 `CUSTOM_TAG` 换成新标签，`docker compose up -d` → 每个站点 `migrate` → 关维护模式 → `deploy_check`。**在第一个失败处停下**，不会自己回退。

做完之后（它会提醒）：**所有平板刷新一次页面**；收银电脑 `Ctrl+Shift+R`；看一眼 Error Log 的条数有没有增加。

`migrate` 之前按 CLAUDE.md 的规则，我先把这次会执行的补丁和结构改动列给你（在开发环境对比 `patches.txt` 得到），你确认了才更新。

### 构建前后的交换区（2026-12-14 起）

构建（`--no-cache`）会把内存页挤进交换区，构建结束后不会自己全部回来。

1. **构建前**：记下已用交换区 `free -m | awk '/^Swap:/ {print $3}'`（即 `health.sh` 的 `swap_used_mb`）。
2. **构建和检查之后**：再看一次。**比构建前多 200 MB 以上**，就在营业时间外解消（下面）。`update.sh` 换过容器后会少一部分，以解消前的实际数字为准。
3. **稳定性计测期间（5.2）不构建。** 必须构建时，解消之后重新起算。

解消前先确认（只读）：`free -m`（`available` 要比已用交换区多 1 GB 以上）、`swapon --show` 里的每个交换区在 `/etc/fstab` 里都有记录（`grep -w swap /etc/fstab`）。时间避开 03:15～03:45 和每小时 00～10 分；不在构建中，没有进行中的订单。

#### ⚠ 解消交换区（确认上面的条件后才执行）

    sudo swapoff -a && sudo swapon -a

执行中不要按 Ctrl+C。报 `Cannot allocate memory` 时停下来，不要重试。完成后 `swapon --show` 确认交换区回来了，再跑一次 `sudo /opt/ury/app/deploy/health.sh record`。

### 升级系统软件包（`apt upgrade`），尤其是内核、GRUB、shim、systemd

这和上面的"放新版本"（`update.sh`）不是一回事：这是升级服务器的 Ubuntu。**自动安全更新不会自己重启**（`Automatic-Reboot "false"`），所以重启要你自己做，并且：

1. **只在闭店后做，人在服务器旁边**（用服务器本机的键盘和屏幕，**不要只靠 SSH**）：卡在 GRUB 时 SSH 连不上。
2. **重启之前**：`df -h /boot`（空间够）、`ls /boot`（看有几套内核）、确认最近一份备份是好的（`backup.sh` 的记录）、**Ubuntu Live USB 在手边**（`server-setup.md` 8.5）。
3. **升级内核、GRUB（`grub*`）、shim、systemd 或 BIOS 之后**：重启，**不碰键盘**，3 分钟内 SSH 要连得上、`docker ps` 里服务都在；**软重启一次、冷启动（`sudo poweroff` 再按电源键）两次**，三次都一次成功才算完。其中任何一次卡在 GRUB：先别重试，按 `server-setup.md` 8.5 处理（在 `grub>` 里别输 `reboot`，先拍照；`Esc` 回菜单选 Ubuntu 可以先进系统）。
4. 重启后的只读检查：`uptime`、`ls /var/run/reboot-required` 已不存在、`ip -br addr`（**地址有没有变**）、`systemctl --failed`、`ufw status`、`docker --version`。
5. **BIOS 设置要保持**（这台 Dell Inspiron 3593，`server-setup.md` 8.5）：**Wake on AC = ON**（来电自动开机）、**TPM 2.0 Security = 关闭**、Secure Boot = 开启、USB Wake Support = 关闭。BIOS 升级、恢复出厂设置、换硬件之后，这几项可能被改回，要重新检查（**Wake on AC 被改回的话，断电后机器不会自己起来**），并重新做第 3 条；Wake on AC 还要再做一次「`sudo poweroff`，拔电源线 10 秒，插回，不碰电源键」的测试。
6. 在 GRUB 里输 `reboot` 会让 Unsafe Shutdowns 增加 1，健康检查会为此发一封邮件（3.1）；这是预期的，不是换盘的理由。启动失败时长按电源键强行关机也会让次数增加（**推断，没有核对这块硬盘的计数规则**）。两种做法都用过，具体各多少次不记得。

### 更新失败时

| 停在哪 | 状态 | 怎么办 |
|---|---|---|
| 备份 | 什么都没改 | 修好备份再来 |
| 开维护模式 / 换镜像 | 数据库没动 | `.env` 的 `CUSTOM_TAG` 改回旧标签，`dc up -d`，关维护模式（`dc exec backend bench --site <站点> set-maintenance-mode off`） |
| `migrate` 中途 | 数据库**可能改了一半** | **不要直接换回旧镜像**（旧代码配新结构同样会出错）。把错误发我；真要回到更新前：按 2.4 用刚才那套备份还原**到原站点**（整站覆盖，先确认），再换回旧标签 |
| `deploy_check` | 已更新，检查有 FAIL | 站点已对内服务；逐条处理 FAIL |

---

## 5. 最小配置的验证（8 GB 的笔记本够不够）

**目的**：试营业（12/14～12/17）用这台笔记本当正式服务器，顺便回答"以后卖给别的店，最小配置写 8 GB 行不行"。**12/18 出结论**（`launch-plan.md` 的检查点）。

### 5.1 要看的指标和"够用"的标准

数字是我的建议【估计】，没有实测依据；试营业第一天看到实际水平后可以调，但**调之前先记下原来的数字和调的理由**，不要因为不达标就改标准。

| # | 指标 | 怎么得到 | 够用的标准 |
|---|---|---|---|
| 1 | 同时开的站点数 | `SITES` | 排练站点 + 正式站点 2 个都开着，下面各项仍达标 |
| 2 | 高峰时**可用内存**（最低值） | `health-*.log` 的 `available_mb` | **不低于 1500 MB**；低于 1000 MB（发了邮件）就是不够 |
| 3 | 高峰时**交换区已用** | `swap_used_mb` | **不超过 500 MB**，并且高峰时不在持续换入换出（`vmstat 5` 的 `si` / `so` 两列基本是 0） |
| 4 | **下单响应时间** | `orders_last_hour`（nginx 记录的 `sync_order`、`add_customer_items`、`make_invoice` 的耗时） | **p95 不超过 1.5 秒，最慢不超过 3 秒**；`slow`（超过 2 秒）每小时不超过 2 次 |
| 5 | 页面打开 | 手工：平板和手机打开菜单 | 店内 2 秒内，手机流量 3 秒内（第一次打开除外） |
| 6 | **长时间运行内存是否持续增长** | 每天同一时刻（例如 15:05，店里闲的时候）各容器的内存，连看 4 天 | 4 天里**每个容器的增长不超过 20%**，可用内存没有一天比一天低。有持续增长：是哪个容器（多半是 `backend` 或 worker），告诉我 |
| 7 | **备份时有没有卡顿** | 一次**在营业时间**手工跑 `backup.sh`，同时在收银台下单 | 下单仍在 3 秒内；`health` 那一小时没有提醒。（正常备份在 03:30，这一项是确认"白天临时要备份也行"） |
| 7b | 磁盘（SSD，影响较小） | `ssd:` 一行的 `used_percent` 和 `written`；`vmstat` 的 `wa` | SSD 自检 `PASSED`、寿命已用低于 80%；4 天的写入量记下来（换算成一年，确认离 SSD 的写入寿命还远）；高峰时 `wa` 基本是 0 |
| 8 | CPU 和温度 | `load`（log 里）；`sensors` | 负载长期不超过 CPU 的核心数；温度不到厂商的上限、没有降频 |
| 9 | 容器有没有被杀 | 邮件「有服务没有在运行」；`dc ps` 的运行时长；`sudo dmesg | grep -i "killed process"` | 4 天里 0 次 |
| 10 | 重启后的恢复 | `server-setup.md` 第 6 节 | 3 分钟内全部服务恢复，不用人管 |

### 5.2 怎么采集

- **报告脚本（12/15 初步、12/18 结论）**：`deploy/stability_report.sh`，**只读日志**。`health.sh record` 每小时除了写内存和 swap，还把**每一单的时间和秒数**存进 `order-times-<日期>.log`（p95 不能用每小时的 p95 去算，要用全部订单）、并在内存那一行加了总内存（算"在用的内存"）。日志保留 `KEEP_LOG_DAYS` 天（**不要改小于 7**，4 天的数据 + 出报告要用）。

      sudo /opt/ury/app/deploy/stability_report.sh preliminary          # 12/15 晚：初步
      sudo /opt/ury/app/deploy/stability_report.sh conclusion --mail    # 12/18：结论（同时发邮件）
      # 期间从 STABILITY_FROM（默认 2026-12-14 08:00:00，写在 /etc/ury/deploy.conf 里可改）算到现在；--from / --to 可以临时指定

  **判定标准（你定的）**：可用内存最低 **≥ 1500 MB**；swap 最多 **≤ 500 MB**；下单 p95（最近排名法，全部订单）**≤ 1.5 秒**；**内存增长 ≤ 20%**（在用内存 = 总内存 − 可用内存；前 12 小时的中位数 → 后 12 小时的中位数）。**结论**要 96 小时的记录和至少 30 单（不够就说“数据不足”，退出码 2，不会给“合格”）；**初步**用现有的数据，并在这些情况下写“要注意”：可用内存不到 2000 MB、swap 在增长（后 12 小时比前 12 小时高 50 MB 以上）、内存每天涨超过 5%（→ 当晚决定要不要换机器）。退出码：0 = 在标准内，1 = 有项目超标，2 = 数据不足。**报告还会列出最慢一单和超过 2 秒的单数（只作参考）**；5.1 里“每个容器的增长”“最慢不超过 3 秒”仍可以手工看。

- **起算时间和交换区**：合格线（≤ 500 MB）和脚本不改。期间里有构建时，先按第 4 节解消交换区，**马上跑一次 `health.sh record`**，用那一刻作为 `--from`（解消之前的读数不计入）。`conclusion` 要从这一刻起满 96 小时的记录，之前的订单也不计入：

      sudo /opt/ury/app/deploy/stability_report.sh preliminary --from "YYYY-MM-DD HH:MM:00"
      sudo /opt/ury/app/deploy/stability_report.sh conclusion  --from "YYYY-MM-DD HH:MM:00" --mail

- **自动**：`health.sh record` 每小时一段（第 3 节），保留 7 天，试营业 4 天都在。12/18 汇总（只读日志；上面的报告脚本已经包含这些，下面是手工看细节用的）：

      grep -h '^== ' /var/log/ury/health-2026-12-1[4-7].log | sed 's/.*available_mb=\([0-9]*\) swap_used_mb=\([0-9]*\).*/\1 \2/' | sort -n | head -3     # 可用内存最低的 3 个小时
      grep -h 'orders_last_hour' /var/log/ury/health-2026-12-1[4-7].log | sort -t= -k4 -n | tail -5                                                  # 最慢的 5 个小时
      grep -h -A14 '^== 2026-12-1[4-7] 15:0' /var/log/ury/health-2026-12-1[4-7].log | grep -E '^== |backend|db-1|queue'                              # 每天 15 点各容器的内存

- **高峰时的手工压测**（试营业第 1 天做一次，20 分钟；**在排练站点上**，产生的都是试营业订单）：
  1. 人：全部店员同时操作 10 分钟：2 台平板各下 5 单，5 部手机扫不同桌的二维码各下 3 单，收银台同时拆单、收款、打印，厨房屏幕开着。这是真实的最坏情况，比脚本可信。
  2. 同时在服务器上开两个窗口看：`vmstat 5`（`si` / `so` / `wa` 列）和 `docker stats`。
  3. 只读的并发请求（不产生数据）：从另一台电脑 `ab -n 2000 -c 20 http://ury.lan/order/`（`sudo apt install apache2-utils`），看 `Time per request` 和失败数。这只压页面和 nginx，不压下单。
  4. 做完跑一次 `sudo /opt/ury/app/deploy/health.sh record`，这一段就是高峰的记录。

  我不用脚本模拟店员下单来代替人（CLAUDE.md 的规则，而且脚本测不出平板和打印的实际情况）。

### 5.3 不够时的对策（从便宜到贵）

| 现象 | 对策 | 代价 |
|---|---|---|
| 可用内存偏低，响应正常 | 把不在用的站点从入口和 `SITES` 里拿掉（12/19 之后排练站点本来就不用了）；`INNODB_BUFFER_POOL` 从 1G 降到 768M | 数据库缓存变小，数据量大了之后变慢 |
| 可用内存低，交换区在涨 | `queue-long` 和 `queue-short` 合成一个 worker（省约 300 MB）；`GUNICORN_WORKERS` 保持 2，**不要减到 1**（一个慢请求会卡住所有人） | 后台任务排队变长（打印、KOT 稍慢） |
| 响应慢但内存够 | 这台是 **SSD，磁盘的影响较小**：先看 CPU（`load` 长期高于核心数；老一代的双核 i5 可能是瓶颈）和有没有在用交换区（`vmstat` 的 `si` / `so`）。磁盘只在两种情况下要看：`vmstat` 的 `wa` 持续很高，或 SSD 快写满 / 寿命将尽（监控会提醒） | CPU 不够只能换机器（方案 C） |
| 以上都不行 | **加内存或换机器**，见 `launch-plan.md` 12/18 检查点的备选方案 | 见那里 |

---

## 6. 切换（12/19）和试营业数据

### 6.1 试营业的订单怎么处理（**已确认 2026-11-16**）

**决定：试营业在排练站点做，数据留在排练站点，不迁移单据；12/19 正式站点从零开始。排练站点保留到 2027 年 2 月底**（之后是否删除，到时列清单再确认）。

- 试营业（12/14～12/17）在**排练站点**上做；**正式站点** 12/10～12/11 就建好并导入了数据包，一直没有开班、没有单据。两个站点是两个数据库，试营业的订单**从来不在**正式的账本里，所以不存在"切换时清空"这个动作，也就没有清错的风险。
- 12/19 切换 = 让 80 端口从排练站点改指正式站点。正式站点的第一张单是 12/20 真正的第一单，发票号从头开始，税务和对账是干净的。
- **排练站点的数据保留**：切换后它退到 8081 端口（只在店内），留作：① 试营业期间的问题排查；② 以后培训新店员、试新版本的地方。它的最后一套备份照常加密存 R2。
- **试营业中改过的东西怎么带到正式站点**：只有数据包里的东西（菜单、价格、桌子、账号、平板）在 12/18 用同一条命令再应用一次（`site-import.md`「12/18 再应用一次」）。**在排练站点的 Desk 里手工改的设置不会自动过去**（比如打印设置、POS Profile 的选项）：试营业期间每改一处，记在一张清单上，12/18 在正式站点上照做，我来核对两个站点的差异（只读对比）。
- **试营业期间新建的店员账号**：加进 Excel，12/18 导入时在正式站点上新建，**密码是新发的**（两个站点的账号密码各自独立）。试营业时店员改过的密码**不会**带到正式站点：12/19 发正式站点的初始密码，培训材料里写明"12/20 第一次登录后再改一次"。
- 平板不用重新登记（设备哈希随数据包过去）；二维码不变（同一个密钥、同一个网址）。

**另一个选择（不建议）**：只用一个站点，试营业结束后把单据删掉。ERPNext 的已提交单据不能干净地删除（发票号、总账、库存流水都留痕），所以不这样做。

### 6.2 12/19 切换步骤【已读代码：机制；待服务器：12/1～12/4 演练一次，用排练站点和一个临时站点互换】

闭店后（12/18 晚上或 12/19）：

1. 排练站点：确认没有开着的班次和进行中的订单（`deploy_check` 的 `open shifts`）。
2. **两个站点都备份**：`sudo /opt/ury/app/deploy/backup.sh`。
3. 正式站点（此时在 8081）：`deploy_check` 是 `0 failed`；`site-import.md` 步骤 10 的清单过一遍；**确认单据是 0**：

       dc exec backend bench --site shop.smst.internal execute frappe.db.count --args '["POS Invoice"]'      # 0

4. 换入口：`/opt/ury/frappe_docker/.env` 里把两行对调

       ACTIVE_SITE=shop.smst.internal
       STAGING_SITE=rehearsal.smst.internal

   `/etc/ury/deploy.conf` 的 `ACTIVE_SITE` 同样改。然后：

       dc up -d frontend frontend-staging

   **Cloudflare 那边什么都不用改**（Tunnel 指向 80 端口，80 端口现在是正式站点）。
5. **所有平板和收银电脑刷新页面，店员重新登录**（两个站点的登录各自独立，用正式站点的账号和初始密码）。
6. 验证（**不产生单据**，`launch-plan.md` 2.5）：手机流量扫一张贴好的二维码 →「未開放」；一台平板 → 等待画面；各角色账号能登录；厨房屏幕账号能登录；QZ 打印一张测试页（不是小票）；`deploy_check` `0 failed`；`health.sh record` 没有提醒；Error Log 干净。
7. 把 `http://ury.lan:8081`（现在是排练站点）告诉店长："这是练习用的，不是真的账"。**最好让它一眼看得出不同**（例如排练站点的公司简称后面加「（練習）」，在 12/1 建站点时就这样做）。

**回退**：第 4 步反过来做（对调回去，`dc up -d frontend frontend-staging`），一分钟内回到排练站点。正式站点上已经产生的真实单据不会消失，所以**只在 12/20 开班之前**才有回退的意义；开班之后出问题是修，不是回退。

12/20 开班后的第一单是真正的第一单。

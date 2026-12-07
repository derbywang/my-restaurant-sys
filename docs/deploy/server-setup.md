# 服务器和站点的建立（部署步骤 1）

状态：2026-11-16 写。**没有任何一步在真实服务器上跑过**：开发容器里没有 docker、nginx、cloudflared。每一步后面标了验证状态：

- 【已读代码】= 对着 frappe_docker 仓库（提交 `fbf76ed`）、Frappe v15 和本仓库的代码核对过，命令和文件名是真的；
- 【待服务器】= 要在服务器上实际做一遍才知道（12/1～12/4 部署演练）；演练后把结果写回这里；
- 【估计】= 我的估计，没有依据代码，要实测。

顺序：本文（服务器 → 镜像 → 站点 → nginx → Tunnel）→ `site-import.md`（导入数据）→ `operations.md`（备份、监控、更新、最小配置验证、切换）。

**服务器**：一台闲置的笔记本电脑（现在是 Windows 11 Pro；Intel Core i5、内存 8 GB、SSD 1 TB），抹掉后装 Ubuntu Server 24.04 LTS（1.0 节）。试营业期间它就是正式服务器，同时用来验证"8 GB 够不够"（`operations.md` 第 5 节，12/18 出结论）。

---

## 0. 公开仓库里绝不放的东西

**这个仓库（`github.com/derbywang/my-restaurant-sys`）是公开的，谁都能读，历史也一样。** 所以下面这些**永远不提交**，也不写进文档、测试、提交说明、Issue：

| 不放 | 放在哪里 |
|---|---|
| 任何密码：数据库 root 密码、账号初始密码、SMTP 密码、R2 的访问密钥、备份加密密码 | 密码管理器；服务器上权限 600 的文件 |
| 二维码签名密钥（`qr_signing_secret`） | 密码管理器；站点里加密保存 |
| `.env`、`/etc/ury/deploy.conf`、`/etc/msmtprc`、rclone 的配置 | 只在服务器上（仓库里只有 `deploy/env.example`、`deploy/ury-deploy.conf.example`，里面没有真值） |
| 站点的 `site_config.json`（含 `encryption_key`、数据库密码）、任何备份文件 | 服务器；加密后在 R2 |
| 填了真实数据的 Excel（店员名单、邮箱）、设备导出文件（凭据哈希）、初始密码文件 | 服务器的 `/home/frappe/pack/`（700）；用完删除 |
| QZ Tray 的私钥和证书（`*.pem`） | `sites/<站点>/private/qz/` |
| Cloudflare Tunnel 的令牌 | 只在安装 cloudflared 的那一条命令里；之后在 Cloudflare 控制台 |
| 顾客资料、真实的订单和小票 | 不出站点 |

`.gitignore` 已经排除 `.env`、`*.pem`、备份和密码文件的常见名字，但**它只是保险，不是保证**：提交前照常看 `git diff --cached --stat`。

**2026-11-16 扫描结果**（全部 195 个提交的历史 + 当前文件）：没有私钥、没有密码或令牌、没有 `.env`、没有站点的 `encryption_key` / 数据库密码 / 二维码密钥 / 设备哈希（用开发站点和测试站点的真实值在历史里搜过，0 处）；邮箱只有测试用的假地址和上游作者的公开地址；`urypos/privateKey.js` 是上游留下的占位符（`"PASTE YOUR KEY HERE"`）。**公开可见但不是机密的**：店名、域名 `smst.app`、打印机和路由器型号、日程。不想公开这些的话告诉我。

如果哪天误提交了机密：**立刻把那个值作废换新**（改历史没有用，公开过就当已泄露），再告诉我清理。

---

## 1. 服务器准备（笔记本，Ubuntu Server 24.04）

### 1.0 笔记本装 Ubuntu 前的确认【待服务器】

这台笔记本现在是 Windows 11 Pro（Intel Core i5、内存 8 GB、SSD）。**装 Ubuntu 会把整块硬盘抹掉，Windows 和里面的所有文件都没有了，不能恢复。** 按顺序做，每做完一项打勾。

**① 先把里面的东西留好（在 Windows 里）**

- [ ] 看一遍「文档」「桌面」「下载」「图片」和 D 盘（如果有），要留的文件拷到 U 盘或别的电脑。浏览器里保存的密码、书签也算。
- [ ] 记下这台电脑的**品牌和型号**（机身底部的标签，或「设置 > 系统 > 系统信息」），以及 CPU 的完整型号（同一页的「处理器」，例如 `Intel(R) Core(TM) i5-8250U`）。发给我：我用它查内存能不能加、电池充电上限怎么设。
- [ ] Windows 的许可证：品牌笔记本的 Windows 11 许可证一般存在主板里，以后重装 Windows 会自动激活，不用记密钥。（以后不打算装回 Windows 的话，这一条可以不管。）

**② BitLocker（硬盘加密）**

Windows 11 Pro 可能开着 BitLocker。我们要抹掉整块硬盘，所以**不需要解密**；但改 BIOS 设置后 Windows 可能要求输入恢复密钥才能再进去，所以**在改 BIOS 之前**先做完 ①。
- [ ] 看一下状态：「设置 > 隐私和安全性 > 设备加密」或「控制面板 > BitLocker 驱动器加密」。
- [ ] 如果开着，而且你还想在装 Ubuntu 之前再进 Windows 几次：先在那一页点「关闭 BitLocker」等它解密完，或者把恢复密钥存到别处（那一页的「备份恢复密钥」）。

**③ 做启动 U 盘（在 Windows 里，不熟悉的人照着做）**

要准备：一个 **8 GB 以上的 U 盘**（里面的东西会全部被删掉）。

1. 用浏览器打开 `https://ubuntu.com/download/server`，点绿色的按钮下载 **Ubuntu Server 24.04 LTS**。得到一个大约 3 GB 的文件，名字像 `ubuntu-24.04.x-live-server-amd64.iso`，在「下载」文件夹里。
2. 打开 `https://rufus.ie`，往下找到「下载」，点最上面那个 `rufus-4.x.exe`（不带 "p" 或 "arm" 的那个）。它不用安装，下载完直接双击运行；Windows 问「是否允许此应用更改设备」时点「是」。
3. 插上 U 盘。Rufus 窗口里：
   - 「设备」：选你的 U 盘（**看清楚容量和名字，别选成别的盘**）；
   - 「引导类型选择」：点右边的「选择」，选第 1 步下载的 `.iso` 文件；
   - 「分区类型」：`GPT`；「目标系统类型」：`UEFI (非 CSM)`；
   - 其余不动，点「开始」。问用哪种模式写入时选「以 ISO 镜像模式写入（推荐）」；提示 U 盘数据会被清除时点「确定」。
4. 等进度条走完显示「准备就绪」（约 5～10 分钟），点「关闭」。在任务栏右下角点「安全删除硬件」后拔出 U 盘。

**④ BIOS 里要看的设置**

关机。按电源键后**立刻连续按** BIOS 键进入设置。各品牌不同：Lenovo 多是 `F1` 或 `F2`（或机身侧面的小孔按钮），Dell `F2`，HP `F10`（或先 `Esc`），ASUS `F2`，富士通 `F2`，NEC `F2`，东芝 / Dynabook `F2`，Panasonic `F2`。进不去的话，在 Windows 里：「设置 > 系统 > 恢复 > 高级启动 > 立即重新启动 > 疑难解答 > 高级选项 > UEFI 固件设置」。

BIOS 的菜单每个品牌不一样，名字只是大致的；找不到就拍张照片发我。

| 看什么 | 一般在哪 / 叫什么 | 要怎样 |
|---|---|---|
| **内存** | Main / Information / System Information | 记下显示的总量（应为 8 GB 左右），以及有没有写插槽（`DIMM 1` / `DIMM 2`、`Slot`）：两个插槽里空一个，就能加内存。拍照发我 |
| **CPU 虚拟化** | Advanced / Security / Configuration 里的 `Intel Virtualization Technology`（`VT-x`） | **Docker 不需要它**（Docker 用的是容器，不是虚拟机），开着关着都可以；建议设为 Enabled，不影响别的 |
| **安全启动（Secure Boot）** | Security / Boot 里的 `Secure Boot` | **保持 Enabled 即可**：Ubuntu 24.04 支持安全启动。只有在 U 盘启动不了、提示 "Security Boot Fail / Verification failed" 时，才把它改成 Disabled 再试 |
| **启动方式** | Boot 里的 `UEFI / Legacy`、`CSM` | 用 **UEFI**（关闭 Legacy / CSM），和 ③ 里 U 盘的设置一致 |
| **断电后自动开机** | Power / Advanced / Config 里的 `AC Recovery`、`Power On AC`、`Restore on AC Power Loss`、`AC Power Recovery` | 有的话设成开机（`Power On` / `Always On`）。**很多笔记本没有这一项**，没有就记下"没有"，见 1.2 的说明 |
| **电池充电上限** | Power / Config 里的 `Battery Charge Threshold`、`Conservation Mode`、`Battery Care`、`ECO 充电` | 有的话设成 60%～80%。没有也没关系，装完 Ubuntu 再看能不能设（1.2） |
| **硬盘模式** | Advanced / Storage 里的 `SATA Mode` / `Intel RST` / `VMD` | 如果是 `Intel RST` / `RAID` / `VMD` 而安装时**看不到硬盘**，改成 `AHCI`（这是 Intel 笔记本装 Linux 最常见的坑） |

改完选「Save & Exit」（多是 `F10`）。

**⑤ 从 U 盘安装**

1. 关机，插上 U 盘和**网线**。按电源键后立刻连续按**启动菜单键**（Lenovo `F12`，Dell `F12`，HP `F9`，ASUS `Esc`，富士通 `F12`，NEC `F12`，Dynabook `F12`），在列表里选 U 盘（名字里有 `UEFI:` 和 U 盘的牌子）。
2. 出现黑底的菜单，选 `Try or Install Ubuntu Server`，回车。等 1～2 分钟。
3. 安装程序是英文的，用方向键、Tab 和回车操作。一路这样选：

   | 画面 | 选什么 |
   |---|---|
   | Language | `English` |
   | Keyboard | 这台电脑的键盘：日语键盘选 `Japanese`，不确定就用 "Identify keyboard" |
   | Type of installation | `Ubuntu Server`（不是 minimized） |
   | Network | 网线那一行应该已经拿到 `192.168.x.y` 的地址。**记下这个地址**。直接 Done |
   | Proxy / Mirror | 不填，Done |
   | Storage | `Use an entire disk`，选那块 SSD；**不要勾 LVM 加密**（"Encrypt the LVM group"：勾了每次开机都要有人输密码，断电后就起不来）。下一页 **把 `ubuntu-lv` 的大小改成最大**（默认只用一半：选 `ubuntu-lv` > Edit > Size 填它显示的最大值），然后 Done > Continue（这一步之后硬盘就被抹掉了） |
   | Profile | Your name：随意；server name：`ury-server`；username：`ury`；密码：新生成一个强密码，**存进密码管理器** |
   | Ubuntu Pro | `Skip for now` |
   | SSH | 勾 `Install OpenSSH server` |
   | Featured snaps | **什么都不选**（不要选里面的 docker：我们用 Docker 官方的版本，1.5） |

4. 等它装完，出现 `Reboot Now`，回车；提示拔 U 盘时拔掉再回车。
5. 重启后出现 `ury-server login:`，用 `ury` 和密码登录，输入 `ip a` 看地址，`free -h` 看内存（应为 7.x Gi），`lsblk` 看硬盘。
6. 之后可以不用这台电脑的键盘了：在你自己的电脑上 `ssh ury@<第 3 步记下的地址>`。把 `lscpu | head -20`、`free -h`、`lsblk -d -o NAME,SIZE,ROTA,MODEL`、`sudo dmidecode -t memory | grep -E "Size|Locator|Type:|Speed"` 的输出发我。

**装不上的常见情况**：启动菜单里没有 U 盘 → BIOS 里把 USB Boot 打开，或换一个 USB 口（用 USB 2.0 的口）；`Verification failed` → 关 Secure Boot；Storage 画面里没有硬盘 → ④ 的硬盘模式改 `AHCI`；网络那一行没有地址 → 网线没插好，或先继续装，之后再配。

### 1.1 安装系统【待服务器】

- Ubuntu Server 24.04 LTS，最小安装，勾选 OpenSSH server；整盘使用；用户名例如 `ury`。
- **用有线网（网线），不要用 Wi-Fi**：平板和收银台都靠它。
- 路由器上给它的网卡做 DHCP 预留（固定 IP），并尽量给本地名字 `ury.lan`（`launch-plan.md` 2.6）。
- **演练期间和到店后的区别（2026-11-20 记）**：演练是在**家里的网络**做的，那台路由器是 Mesh 路由器，只能用手机 App 管理，**没法做 DHCP 预留**，所以演练期间服务器用**DHCP 分配的地址**（会变；变了要告诉我，`.env` 里的 `LAN_IP`、`compose` 发布的地址和打印机记录的地址都要跟着改）。**这不是正式状态：到店后必须在店里的路由器上给服务器的有线网卡做 DHCP 预留**（并给本地名字 `ury.lan`），打印机同样要预留（演练期间打印机先走 Wi-Fi，计划换成有线，**换了线 IP 会变**，要把新地址告诉我，打印机记录里的地址跟着改）；做完再把 `LAN_IP`、打印机地址改成预留的地址，并重跑「开机后的自检」（第 6 节）。**预留没做就开店，路由器一重启地址可能就变了，平板和收银台会连不上。**
  - **为什么地址一变就连不上**：`compose.ury.yaml` 把 80 和 8081 端口**只发布在 `.env` 的 `LAN_IP` 和 `127.0.0.1` 上**（1.4）。服务器的地址变了，`LAN_IP` 就不再是网卡上的地址：平板、收银台、厨房屏连不上；重启后 Docker 还可能因为"无法分配请求的地址"起不来 web 容器。
  - **变了以后怎么办**：把 `.env` 的 `LAN_IP` 改成现在的地址，`dc up -d`，再重跑第 6 节的自检；打印机、平板上写的地址（如果用的是 IP 而不是 `ury.lan`）也要改。**根本的办法是路由器做 DHCP 预留。**
  - **监控会发现**：`health.sh` 每小时比较 `.env` 的 `LAN_IP` 和网卡的实际地址，**不一致第一次就发邮件**（标题"服务器的地址变了"，不防抖），每日报告里有一行"服务器地址"，稳定性报告里不一致算一个不合格项。还没有 `.env`（没部署）时不检查。
- 时区和时间：

      sudo timedatectl set-timezone Asia/Tokyo
      timedatectl            # 确认 "System clock synchronized: yes"

### 1.2 笔记本特有的设置【待服务器】

| 项 | 做法 | 为什么 |
|---|---|---|
| **合盖不休眠** | **已在服务器验证（2026-11-21，见第 8 节）**：不改主文件，新建 `/etc/systemd/logind.conf.d/ury-lid.conf`，写 `[Login]` 加 `HandleLidSwitch=ignore`、`HandleLidSwitchExternalPower=ignore`、`HandleLidSwitchDocked=ignore`；`sudo systemctl kill -s HUP systemd-logind` 让它重读（不用 restart，restart 可能影响登录会话），再重启一次最稳 | 默认合盖就挂起，服务器就没了 |
| **彻底禁用休眠和挂起** | `sudo systemctl mask sleep.target suspend.target hibernate.target hybrid-sleep.target` | 防止任何原因进入睡眠 |
| **屏幕自动关** | `/etc/default/grub` 的 `GRUB_CMDLINE_LINUX_DEFAULT` 加 `consoleblank=60`，`sudo update-grub` | 屏幕常亮发热、耗电 |
| **电池** | 首选：把充电上限设到 60%～80%（`cat /sys/class/power_supply/BAT0/charge_control_end_threshold` 有这个文件就能设；没有的话看 BIOS 里有没有"电池保养模式"）。做不到又能拆电池：拆掉电池，配 UPS。 | 24 小时满电插着，电池会鼓包，是**安全问题**。电池留着的好处：它本身就是一个小 UPS |
| **断电后自动开机** | BIOS 里找 "AC Recovery / Power On AC / Restore on AC Power Loss" 设为开机。**很多笔记本没有这一项**：没有的话，有电池时短时间断电不受影响；长时间断电后要有人按电源键（写进故障预案） | 夜里跳闸后第二天早上服务器要在 |
| **散热和摆放** | 放在通风、不会被碰到和泼到水的地方（不是厨房），垫高让底部进风；**建议开着盖**（很多机型从键盘面散热），屏幕会自己关；不要放在抽屉或柜子里 | 24 小时运行，过热会降频或关机 |
| **UPS（建议）** | 小型 UPS（约 ¥8,000～15,000，【估计】）接**路由器和光猫**；笔记本有电池时自己不需要 | 断电时笔记本靠电池还活着，但路由器没电，平板一样连不上 |
| **硬盘（SSD）** | `sudo apt install smartmontools && sudo smartctl -a /dev/nvme0`（SATA 的 SSD 是 `/dev/sda`；`lsblk -d` 看是哪个）看一次：`SMART overall-health` 是 `PASSED`，`Percentage Used`（寿命已用）是多少。把设备名填进 `/etc/ury/deploy.conf` 的 `SSD_DEVICE`，监控每小时记录、超过 80% 或自检不通过时发邮件（`operations.md` 第 3 节） | 闲置的旧机器，SSD 可能已经用了不少；SSD 坏之前往往没有征兆，所以看寿命和备份 |
| **温度** | `sudo apt install lm-sensors && sensors`，高峰时看一眼（`operations.md` 第 5 节的记录里有负载） | 确认散热够 |

CPU 是 Intel Core i5（具体型号待告知，1.0 节 ⑤ 第 6 步的输出发我）：镜像是 `linux/amd64`，任何一代 Core i5 都可以；代数影响的是速度（`operations.md` 第 5 节会量出来）。

### 1.3 交换区（8 GB 内存必须有）【待服务器】

    sudo fallocate -l 4G /swapfile && sudo chmod 600 /swapfile && sudo mkswap /swapfile && sudo swapon /swapfile
    echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab
    echo 'vm.swappiness=10' | sudo tee /etc/sysctl.d/99-ury.conf && sudo sysctl --system
    free -h      # Swap: 4.0Gi

（安装时已经建了 swap 的话，把它调到 4 GB 即可。`swappiness=10`：内存真不够才用交换区，平时不用。）

### 1.4 自动更新、防火墙、SSH【待服务器】

- **安全更新自动装，但不自动重启**：`sudo apt install unattended-upgrades`（默认只装安全更新）；确认 `/etc/apt/apt.conf.d/50unattended-upgrades` 里 `Unattended-Upgrade::Automatic-Reboot "false";`。需要重启的更新，闭店后手工重启（每月一次，写进 `operations.md` 的例行事项）。
- **防火墙**：

      sudo ufw default deny incoming && sudo ufw default allow outgoing
      sudo ufw allow from <店内网段，如 192.168.1.0/24> to any port 22 proto tcp
      sudo ufw enable

  **注意：Docker 发布的端口不经过 ufw**（Docker 自己写 iptables 规则）。所以 80 和 8081 端口不是靠 ufw 限制的，而是 `compose.ury.yaml` 里**只发布在店内网卡的 IP 和 127.0.0.1 上**（`LAN_IP`）。路由器不做任何端口转发（`launch-plan.md` 2.6）。
- **SSH**：只用密钥登录（`PasswordAuthentication no`），只从店内网络。（演练服务器已关闭密码登录，做法和记录见 8.12。）

### 1.5 Docker 和工具【待服务器】

    # Docker 官方源（https://docs.docker.com/engine/install/ubuntu/ 的步骤），然后：
    sudo usermod -aG docker ury            # 重新登录生效
    sudo systemctl enable docker           # 开机自启；容器的 restart 策略是 unless-stopped，开机后自己起来
    sudo apt install -y git rclone msmtp msmtp-mta openssl smartmontools
    docker compose version                 # v2

---

## 2. 镜像：在服务器上拉代码构建

### 2.1 取代码【已读代码】

    sudo mkdir -p /opt/ury && sudo chown ury: /opt/ury && cd /opt/ury
    git clone https://github.com/frappe/frappe_docker && git -C frappe_docker checkout fbf76ed
    git clone https://github.com/derbywang/my-restaurant-sys app

- `frappe_docker` 固定在开发环境用的同一个提交（`fbf76ed`）：`deploy/nginx-template.conf` 是照这个提交的模板改的，升级 frappe_docker 时要重新对比。
- `app` 是本仓库：只用它的 `deploy/` 目录（脚本、模板、compose 文件）；**应用代码本身是构建镜像时由 bench 另外拉的**（下一步的 `apps.json`）。两者要是同一个版本：都用同一个标签。

### 2.2 给要部署的版本打标签（在开发电脑上）【已读代码】

    git tag deploy-2026-12-01 && git push upstream deploy-2026-12-01

每次部署一个新标签（`deploy-<日期>`）。标签不会动，服务器上建的镜像和它一一对应；出问题能准确回到上一个。

### 2.3 `apps.json`【已读代码】

    cd /opt/ury/frappe_docker
    cp ../app/deploy/apps.json apps.json
    # 把 REPLACE_WITH_THE_RELEASE_TAG 换成上一步的标签
    git -C ../app fetch --tags && git -C ../app checkout deploy-2026-12-01

`deploy/apps.json` 把版本**固定**在开发环境现在用的：ERPNext `v15.124.2`、HRMS `v15.64.7`；Frappe 在构建命令里固定（`v15.125.0`）。**不要用 `version-15` 分支名**：那样每次构建拿到的版本都不同，等于在正式环境做没测过的升级。升级这三个要先在开发环境做 CLAUDE.md「升级 ERPNext / Frappe 时必须运行的回归测试」。

仓库是公开的，不需要访问令牌。

### 2.4 构建【已读代码：命令和参数；待服务器：能否成功、要多久】

    cd /opt/ury/frappe_docker
    docker build \
      --no-cache \
      --build-arg=FRAPPE_PATH=https://github.com/frappe/frappe \
      --build-arg=FRAPPE_BRANCH=v15.125.0 \
      --build-arg=PYTHON_VERSION=3.14 \
      --build-arg=NODE_VERSION=24 \
      --secret=id=apps_json,src=apps.json \
      --tag=ury:deploy-2026-12-01 \
      --file=images/custom/Containerfile .

- Python 3.14、Node 24、MariaDB 11.8 和开发环境一致（开发环境是 Python 3.14.10、Node 24.22、MariaDB 11.8.6）。
- **前端会在构建里一起生成**：`Containerfile` 用 `bench init --apps_path=apps.json`，装每个应用时会构建它的前端；ury 的 `package.json` 的 `build` 会依次构建 mosaic、pos、frontend、self-order。构建完确认四个画面都在。查应用目录里的构建结果，不查 `sites/assets`（它是容器启动时才建立的链接）。【2026-11-30 服务器：`apps/ury/ury/public` 下四个目录存在；下面这条命令整体：待服务器】

      docker run --rm --entrypoint sh ury:deploy-2026-12-01 -c 'cd /home/frappe/frappe-bench/apps/ury/ury && n=0; for f in public/order/index.html public/pos/index.html public/ury/index.html public/mosaic/index.html www/order.html www/pos.html www/ury.html www/mosaic.html; do if test -s $f; then n=$((n+1)); else echo "missing: $f"; fi; done; echo "built=$n/8"'

  期望 `built=8/8`；少了哪个，那个画面就是空白页。
- **内存**【估计】：构建时 yarn 和 vite 同时吃内存，峰值估计 3～4 GB。8 GB 的机器上：
  1. **先停掉服务再构建**（第一次构建时本来就没有服务在跑；以后更新是闭店后做）：`docker compose ... stop`，建完再起。
  2. 仍然不够（构建被杀，`dmesg | grep -i "out of memory"` 有记录）：临时加交换区 `sudo fallocate -l 4G /swapfile2 && sudo chmod 600 /swapfile2 && sudo mkswap /swapfile2 && sudo swapon /swapfile2`，建完 `sudo swapoff /swapfile2 && sudo rm /swapfile2`。会慢，但能过。
  3. 还是不行：**在开发电脑上构建，传到服务器**（开发电脑也要是 x86-64）：

         docker save ury:deploy-2026-12-01 | gzip > ury-image.tar.gz     # 开发电脑
         scp ury-image.tar.gz ury@ury.lan:/opt/ury/
         gunzip -c /opt/ury/ury-image.tar.gz | docker load               # 服务器

- **实测（2026-11-22，演练服务器，8 GB）：构建用了约 13 分钟（日本时间 10:35:33 到 10:48:52，`EXIT=0`），镜像占磁盘约 5.5 GB。** 先前的估计是 15～40 分钟，实际更快（网络好、缓存为空也只构建一次）。`bench version`：erpnext 15.124.2、frappe 15.125.0、hrms 15.64.7、ury 3.0.0-beta.1；四个前端画面的文件都在。
- **放后台运行，SSH 断了也不会中断**（日志写进文件，用 `tail -2` 看进度；时间是服务器的日本时间）。演练时用的就是这条（`<标签>` 换成要部署的标签）：

      cd /opt/ury/frappe_docker
      nohup setsid bash -c 'echo "START $(date -Is)"; docker build --no-cache --progress=plain --build-arg=FRAPPE_PATH=https://github.com/frappe/frappe --build-arg=FRAPPE_BRANCH=v15.125.0 --build-arg=PYTHON_VERSION=3.14 --build-arg=NODE_VERSION=24 --secret=id=apps_json,src=apps.json --tag=ury:<标签> --file=images/custom/Containerfile .; rc=$?; echo "EXIT=$rc $(date -Is)"' > /opt/ury/build-<标签>.log 2>&1 < /dev/null &

  日志里要有 `START` 和 `EXIT=0` 才算成功；`EXIT` 不是 0 时先读日志的最后 60 行和 `grep -n -iE "killed|error|ENOSPC|ETIMEDOUT|ECONNRESET|could not resolve"`，判断是内存、网络、磁盘还是应用本身的错误，**不要盲目重跑**。
- 旧镜像保留最近两个（回退用），更早的 `docker image rm`。
- **构建必须带 `--no-cache`**（2026-12-07）：`apps.json` 是用 `--secret` 传的，secret 的内容不进缓存键，只改标签名时“装应用”那一层不会失效，会得到旧代码的“新镜像”（构建 5 秒、日志里一堆 `CACHED`，没有任何报错）。**构建完先查内容再叠字体层**：镜像里要有这次新加的文件和字符串（例如 `public_gate.py`、某个新字段名），`EXIT=0` 不能证明内容是新的。耗时明显短于约 13 分钟（不到 5 分钟）就按异常处理。
- 后台命令后终端若显示 `[1]+ Done`，那是 setsid 的启动进程退出，不是构建结束；看日志里的 `EXIT=`。

### 2.4.1 加日文字体的一层（叠加构建，2026-11-23）【文件已写、没有在服务器上构建过；待服务器】

**为什么**：小票由服务器画成图片再发给打印机（`wkhtmltoimage`），所以镜像里要有日文字体。frappe_docker 构建出来的镜像只有 DejaVu（演练服务器的 backend 容器里 `fc-list` 共 8 个字体，全是 DejaVu，`fc-list :lang=ja` 没有输出），**不装字体，纸上和 PDF 里的日文全是方块**。开发容器里有 Noto Sans JP（手工放在 `~/.local/share/fonts`），所以一直没发现。

**做法**：`deploy/Containerfile.fonts`（本仓库）在已经建好的镜像上再加一层：`apt-get install fonts-noto-cjk`（Debian 的 Noto CJK，镜像基于 Debian trixie，包版本 20240730，约 90 MB），最后一步检查 `fc-list :lang=ja` 里有 `Noto Sans CJK JP`，没有就**构建失败**。frappe_docker 的 `Containerfile` 不改。

**标签命名**：
- 演练站点：基础镜像 `ury:deploy-drill-2026-11-21`（已有），叠加后是 `ury:deploy-drill-2026-11-21-fonts`。
- **以后正式构建**：先把 2.4 的构建标成 `ury:<标签>-base`，再叠加成 `ury:<标签>`（`update.sh` 用的是最终标签，**不用改**）：

        docker build --build-arg BASE_IMAGE=ury:<标签>-base --tag ury:<标签> --file /opt/ury/app/deploy/Containerfile.fonts /opt/ury/app/deploy

**演练服务器上的步骤**（每一步写不写、预期、时间；你在服务器上做，窗口 1，tmux 里）：

| # | 命令 | 写不写 | 预期 | 时间 |
|---|---|---|---|---|
| 1 | `dc exec backend bench --site drill.localhost backup` 然后 `dc exec backend ls -l sites/drill.localhost/private/backups/` | **写**：新备份文件（换标签前先备份） | 多出一对新文件，时间是日本时间，数据库备份比 1 MB 大一点 | 约 30 秒 |
| 2 | `git -C /opt/ury/app remote -v` | 只读 | 列出这个检出的远程名字和地址（**不要假设它叫 `origin`**）；**下面第 3、4 步里的 `<远程名>` 按这里的输出填**。地址指向本仓库的 GitHub；输出里没有密码，但有仓库地址，不要贴进文档 | 几秒 |
| 3 | `git -C /opt/ury/app fetch <远程名>` ；`git -C /opt/ury/app diff --stat deploy-drill-2026-11-21 <远程名>/main -- deploy` | 第 1 条改 `.git`（只取回，不改工作文件）；第 2 条只读 | **只有** `deploy/Containerfile.fonts`（新增）。如果还有别的 `deploy/` 文件被改，**先停下来告诉我** | 约 10 秒 |
| 4 | `git -C /opt/ury/app checkout --detach <远程名>/main` | **写**：服务器上的代码检出换到最新（演练用的镜像不是从这里构建的，这里只提供 `deploy/` 下的脚本和文件） | `HEAD is now at …`；`ls /opt/ury/app/deploy/Containerfile.fonts` 有这个文件 | 几秒 |
| 5 | `cd /opt/ury/app && docker build --build-arg BASE_IMAGE=ury:deploy-drill-2026-11-21 --tag ury:deploy-drill-2026-11-21-fonts --file deploy/Containerfile.fonts deploy 2>&1 \| tee ~/build-fonts.log \| tail -15` | **写**：多一个镜像；**要联网**（下载约 57 MB 的包）；磁盘约增加 100～200 MB【估计】 | 最后是 `naming to … ury:deploy-drill-2026-11-21-fonts`，没有 `ERROR`；构建里的 `fc-list … \| grep -q` 通过，否则构建失败 | 约 1～3 分钟【估计】 |
| 6 | `docker run --rm --entrypoint fc-list ury:deploy-drill-2026-11-21-fonts :lang=ja family \| sort -u` | 只读（起一个临时容器，用完就删） | 列出 `Noto Sans CJK JP`（还有 HK、KR、SC、TC 和 Mono、Serif 的几个）；**不是空的** | 约 5 秒 |
| 7 | `sed -i 's/^CUSTOM_TAG=.*/CUSTOM_TAG=deploy-drill-2026-11-21-fonts/' /opt/ury/frappe_docker/.env` ；`grep '^CUSTOM_TAG=' /opt/ury/frappe_docker/.env` | **写**：`.env` 里一行。**旧值是 `deploy-drill-2026-11-21`，回滚时改回它** | `CUSTOM_TAG=deploy-drill-2026-11-21-fonts` | 几秒 |
| 8 | `cd /opt/ury/frappe_docker && dc up -d` | **写**：用新镜像重建 backend、scheduler、队列、websocket 等容器（`sites` 在卷里，数据不动；**容器里的 `/home/frappe/pack` 会消失**，导入已完成，不影响 H 步，初始密码文件在 `sites` 卷里不受影响） | 一串 `Recreated` / `Started`；`configurator` 跑完退出 0；刚起来时 `curl` 可能返回 502，**等 1 分钟** | 约 1～2 分钟 |
| 9 | `dc ps --format '{{.Service}} {{.State}}' \| sort`；`curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1/` | 只读 | 10 个服务 `running`；`200`（或和之前相同） | 约 10 秒 |
| 10 | `dc exec backend fc-list :lang=ja family \| sort -u`；`dc exec backend which wkhtmltoimage` | 只读 | 有 `Noto Sans CJK JP`；`/usr/local/bin/wkhtmltoimage` | 几秒 |
| 11 | 数据还在：`dc exec backend bench --site drill.localhost execute frappe.client.get_count --kwargs '{"doctype":"URY Table"}'`（预期 10）；Branch（预期 1）；初始密码文件在；`deploy_check.run` | 只读 | 和换标签前相同；`deploy_check` 0 failed | 约 1 分钟 |

**验收（照这个顺序，不能跳）**：① 第 10 步 `fc-list :lang=ja` 有日文字体；② 在 `http://drill.localhost:8080/app/ury-receipt-printer/レジ`（Administrator）按「テスト印刷」，**纸上的日文是字，不是方块**（标题「テスト印刷」、「紙幅 80 mm（576 点）」、「アドレス」「方式」）；③ **纸宽框没变**：框的左右两边都贴到纸边，右边的「右 ▶」看得见（和 `printer.md` 第 13 节的判断一样）；④ 纸约 6～7.5 厘米长。**这一步会出纸，只做一次**。`fc-list` 没有日文字体之前**不要按**。

**回滚（改回旧标签）**：`sed -i 's/^CUSTOM_TAG=.*/CUSTOM_TAG=deploy-drill-2026-11-21/' /opt/ury/frappe_docker/.env`，`cd /opt/ury/frappe_docker && dc up -d`，再做第 9、11 步；第 10 步的 `fc-list :lang=ja` 应该又变回没有输出（回滚成功的标志）。叠加层不改数据库、不跑 migrate，**所以回滚不需要还原备份**；备份只是换标签前的保险。新镜像 `ury:deploy-drill-2026-11-21-fonts` 回滚后留着，不用删（要删先问负责人）。

**在开发机上验证过的（只读渲染，不碰打印机）**：用 Debian trixie 的 `fonts-noto-cjk`（20240730，和镜像同版本）画 80 mm 的 `ご請求明細` / `領収書` 样本，和开发容器里现在用的 Noto Sans JP **逐像素比较：0 个像素不同**（尺寸都是 576×1010 点，一行字数、换行位置、字宽、粗体都一样；用 Debian 的默认 fontconfig 规则，不指定字体时汉字取的是 JP 字形，和显式指定 `Noto Sans CJK JP` 0 个像素不同，和 SC 版不同 4500 个像素、和 KR 版不同 863 个像素）。**没有验证的**：在真实的服务器镜像里的渲染（上面验收第 ②③ 步就是）；容器里 fontconfig 的默认规则和开发机完全一样（我只在开发机上用了系统规则加这个包）；叠加层构建能不能在服务器上成功（开发容器里没有 Docker，没有构建过）。

**实测记录（2026-11-23，演练站点 `drill.localhost`，按上面的 11 步做的，验收通过）：**

| 步骤 | 结果 |
|---|---|
| 取代码 | `git fetch` 取到 `1914b90`；`deploy/` 下只多了 `Containerfile.fonts`（和预期一致） |
| 换标签前备份 | `20261123_073643`（日本时间） |
| `docker build` | 成功，日志在服务器的 `~/build-fonts.log`。新镜像 `ury:deploy-drill-2026-11-21-fonts` **5.71 GB**，旧镜像 5.54 GB，**增加约 170 MB**（比我之前估计的约 90 MB 大，原因没有查，**没有验证**；我的 90 MB 是在开发机上解包后量的字体目录大小） |
| 单独验证新镜像 | `docker run … fc-list :lang=ja`：有 `Noto Sans CJK JP`，共 **15 个字体族**（含 HK、KR、SC、TC，以及 Serif 和 Mono） |
| 换标签 | `.env` 的 `CUSTOM_TAG` 从 `deploy-drill-2026-11-21` 改成 `deploy-drill-2026-11-21-fonts`；`dc up -d` 后 10 个服务 `running`，`curl` 200 |
| 容器里 | backend 容器的 `fc-list :lang=ja` 有日文字体；`wkhtmltoimage` 在 `/usr/local/bin` |
| **最终验收** | 「テスト印刷」出纸：**日文全部是字，不是方块**；纸宽框左右两边贴纸边，「◀ 左」「右 ▶」都在；切刀正常；**ePOS-Print 经 backend 容器直打** |

**没验证的：** 带日文菜名的真实账单和領収書的版面（只看了测试页）、钱箱、长时间稳定性、有线断开后的恢复。打印机稳定性测试 2026-11-26 已做第一轮（见 `printer.md` 第 20 节，其中长时间稳定性用测试页测过），到店再做一次稳定性测试（`printer.md` 第 20 节），并完成 `launch-plan.md` 第 22a～22e 项；其余放在到店后的实机验证里（`printer.md` 第 5、19 节）。

**构建时的一个警告（不影响）：** `docker build` 报 `InvalidDefaultArgInFrom`：`Containerfile.fonts` 的 `ARG BASE_IMAGE` 没有默认值，`FROM ${BASE_IMAGE}` 在检查阶段看到的是空名字。构建时我们总是传 `--build-arg BASE_IMAGE=…`，所以没有实际问题。**待办**：给它一个默认值把警告消掉（见 `launch-plan.md` 第 28 项），先不改。

### 2.5 `.env`【已读代码】

    cd /opt/ury/frappe_docker
    cp ../app/deploy/env.example .env && chmod 600 .env
    sed -i 's|^CUSTOM_TAG=.*|CUSTOM_TAG=<标签>|; s|^ACTIVE_SITE=.*|ACTIVE_SITE=<站点>|; s|^STAGING_SITE=.*|STAGING_SITE=<另一个站点>|' .env
    PW=$(openssl rand -hex 24); sed -i "s|^DB_PASSWORD=.*|DB_PASSWORD=${PW}|" .env; unset PW
    nano .env                      # 只改 LAN_IP=（用 `ip -br addr` 现查的地址）

- **数据库 root 密码用 `openssl rand -hex 24`，用 `sed` 直接写进 `.env`，密码不出现在屏幕上，也不进聊天或 shell 历史。**（原先写的是 `openssl rand -base64 24`：base64 的输出可能含 `/`、`+`、`=`，`sed` 里 `/` 会和分隔符冲突，别的工具里 `=`、`+` 也要转义；hex 只含 0-9 和 a-f，48 个字符，强度同样是 192 位，没有这些问题。）
- 需要存进密码管理器时，在服务器终端里 `grep ^DB_PASSWORD /opt/ury/frappe_docker/.env`，复制走，然后 `clear`；**不要贴到聊天里**。
- **`LAN_IP` 是这台服务器当时在店内网络里的地址，不写进文档和提交**（公开仓库，第 0 节）；地址变了要重写（`health.sh` 会发现不一致）。
- 检查（密码和地址被遮住，可以贴出来）：

      stat -c '%a %U' .env; grep -c '^DB_PASSWORD=[0-9a-f]\{48\}$' .env; grep -c '^LAN_IP=[0-9]' .env
      sed -E 's/^(DB_PASSWORD|LAN_IP)=.*/\1=<hidden>/' .env | grep -vE '^#|^$'

  预期：`600 ury`、两个 `1`，其余项是你填的值。

### 2.6 启动【已读代码：文件和服务名；待服务器：实际起得来】

以后所有 compose 命令都带这四个文件。写成一个别名，放进 `~/.bashrc`：

    alias dc='docker compose --project-directory /opt/ury/frappe_docker -f /opt/ury/frappe_docker/compose.yaml -f /opt/ury/frappe_docker/overrides/compose.mariadb.yaml -f /opt/ury/frappe_docker/overrides/compose.redis.yaml -f /opt/ury/app/deploy/compose.ury.yaml'

    source ~/.bashrc                      # 先单独运行这一条，让别名生效
    dc config >/dev/null && echo OK      # 再运行这一条：先检查四个文件合起来没有错
    dc up -d
    dc ps                                # configurator 是 exited（它只跑一次），其余都是 running

- **`source ~/.bashrc` 和 `dc` 不能写在同一行**：别名在整行读完之后才生效，同一行里紧跟着用 `dc` 会报找不到命令。分成两条运行（先 `source`，下一条再用 `dc`），或者新开一个终端。
- **刚 `dc up -d` 之后立刻 `curl` 会得到 `502`**（backend 还在启动）。等约一分钟再试，站点还没建时应当返回 `404`（说明 nginx 和 backend 通了）。

`deploy/compose.ury.yaml` 加了什么：

| 加的东西 | 说明 |
|---|---|
| 两个入口 | `frontend`：80 端口 → **在用的站点**（`ACTIVE_SITE`），平板、收银台和 Tunnel 都走它；`frontend-staging`：8081 端口 → **另一个站点**（`STAGING_SITE`），只在店内网络 |
| 端口只发布在 `LAN_IP` 和 `127.0.0.1` | 见 1.4：ufw 管不到 Docker 的端口 |
| 我们的 nginx 模板 | 挂载 `deploy/nginx-template.conf` 覆盖镜像里的（第 4 节） |
| 每个容器的内存上限、数据库缓冲池 1 GB、redis 缓存上限 256 MB | 见下表 |

**内存分配（8 GB）**【估计，试营业时实测后改，`operations.md` 第 5 节】：

| 容器 | 做什么 | 预计常用 | 上限（`mem_limit`） |
|---|---|---|---|
| `db`（MariaDB） | 数据库；`innodb-buffer-pool-size=1G` | 1.2 GB | 1800 MB |
| `backend`（gunicorn） | 网页和接口；**2 个 worker × 4 线程** | 0.7～1.0 GB | 1800 MB |
| `queue-short`、`queue-long` | 后台任务（KOT、打印、通知） | 各 0.3 GB | 各 700 MB |
| `scheduler` | 定时任务 | 0.15 GB | 400 MB |
| `websocket`（socketio） | 实时推送 | 0.1 GB | 256 MB |
| `redis-cache`、`redis-queue` | 缓存和队列 | 各 0.05 GB | 各 300 MB |
| `frontend`、`frontend-staging`（nginx） | 两个入口 | 各 0.02 GB | 各 128 MB |
| cloudflared（装在系统上，不在 Docker 里） | Tunnel | 0.05 GB | — |
| 系统本身 | | 0.5 GB | — |
| **合计** | | **约 3.5～4 GB** | |

- **worker 数**：2 个 worker × 4 线程 = 同时处理 8 个请求。一家店（两三台收银 / 点单设备、2 台平板、十几个扫码的顾客、厨房屏幕）够用【估计】。**不要为了"快"加 worker**：每个 worker 约 300～400 MB。
- **排练站点和正式站点能不能同时开：能。** 两个站点在同一套容器里（同一个 bench，各自一个数据库），第二个站点**不会多出一套进程**，只多一个数据库的数据和缓存，估计多用 100～300 MB。所以不需要"排练站点用完先停"；真到内存不够时的对策在 `operations.md` 第 5 节（其中一条就是把不用的站点从 `SITES` 和入口里拿掉）。
- 容器超过上限会被杀掉并自动重启（`restart: unless-stopped`），监控会发现（`health.sh` 记录每个容器的内存；服务不在运行时发邮件）。

### 2.7 实时推送在容器里要补的设置【已读代码：原因；待服务器：这样设是否就通】

    dc exec backend bench set-config -g webserver_host backend
    dc exec backend bench set-config -gp webserver_port 8000
    dc restart websocket

原因：Socket.IO 验证登录时要回头问 web 服务器（`frappe/realtime/utils.js` 的 `get_url`）。没设 `webserver_host` 时它用请求的 `Origin`，也就是 `http://<站点名>`，在容器里解析不到这个名字；设了之后去 `http://backend:8000`。开发环境里对应的是 `webserver_host = 127.0.0.1`（CLAUDE.md）。

**验证**（数据导入后）：收银台 `/pos` 下一单，厨房屏幕 `/mosaic/<生产单位>` 不刷新就出现；CLAUDE.md 里 KOT 出错提醒的手动验证也做一次。

---

## 3. 建站点

站点名不是网址，只是 bench 里的名字（哪个站点应答，由 nginx 的 `FRAPPE_SITE_NAME_HEADER` 决定，不看浏览器里的域名）。建议：

| 站点 | 名字 | 什么时候建 |
|---|---|---|
| 排练站点（试营业用） | `rehearsal.smst.internal` | 12/1～12/4 部署演练 |
| 正式站点 | `shop.smst.internal` | 12/10～12/11 |

### 3.1 新建【已读代码：命令；待服务器】

**密码一律交互输入，不写在命令行里**（命令行会进 shell 历史，容器里的进程参数也看得到）。需要把密码从密码管理器粘贴进去，所以要用能粘贴的终端：Windows PowerShell 里 `ssh -t -i $env:USERPROFILE\.ssh\ury_server ury@<服务器地址>`，进去后**在 tmux 里运行**（SSH 断了命令也不会中断）：

    tmux new -s site          # 断线后用 tmux attach -t site 回来；没有 tmux 就先 sudo apt install tmux
    cd /opt/ury/frappe_docker
    dc exec backend bench new-site drill.localhost \
        --mariadb-user-host-login-scope='%' \
        --db-root-username root \
        --install-app erpnext --install-app hrms --install-app ury

| 提示 | 填什么 |
|---|---|
| `MySQL root password:` | 数据库 root 密码，**就是 `.env` 里的 `DB_PASSWORD`**（2.5 生成的那串，已存进密码管理器），粘贴，屏幕不回显 |
| `Set Administrator password:` 和 `Re-enter Administrator password:` | 当场想一个，**同时存进密码管理器**，输入两次，不回显 |

- 站点名必须和 `.env` 的 `ACTIVE_SITE` 完全一样（nginx 按它找站点目录）；排练站点用 `rehearsal.smst.internal` 时，`.env` 的 `ACTIVE_SITE` 也要是它。
- **不要**写 `--db-root-password "$(grep ^DB_PASSWORD= … .env …)"`：这样密码会出现在容器的进程参数里。也不要写 `--admin-password`。
- 交互提示的行为来自 Frappe 源码（`frappe/database/mariadb/setup_db.py` 的 `getpass`、`frappe/utils/install.py` 的 `get_admin_password`）【2026-11-22 读代码；服务器上第一次运行时核对】。
- 安装 ury 时 `after_install` 分步执行，哪一步出错会写明（`ury/install.py`）。
- 两个站点的 `encryption_key` **各不相同**，它是解开站点里所有加密值（二维码密钥等）的钥匙：**随备份成套保管**，不单独拷来拷去（`launch-plan.md` 2.6）。**但新建的站点一开始没有它**（2026-11-22 实测更正）：Frappe 在第一次保存「密码类型」的值时才生成并写进 `sites/<站点>/site_config.json`（`frappe/utils/password.py` 的 `get_encryption_key`），所以空站点的配置里只有 `db_name`、`db_password`、`db_type` 和你设的 `allow_tests`。见 3.4。

**排练站点的公司名带「（練習）」（2026-11-16 确认）**：12/1 建排练站点、走设置向导时，公司名填「三友寿司（練習）」（正式站点填正式的公司名）。这样画面、小票和报表上一眼能看出是练习用的，不会把 `http://ury.lan:8081`（切换后的排练站点）当成真的账。**分店名、餐厅名、Profile 名两个站点必须相同**（数据包和二维码按这些名字找），只有公司名不同。【待服务器：公司名在哪些画面和小票上显示，建好后看一遍】

### 3.2 站点级设置【已读代码】

    dc exec backend bench --site rehearsal.smst.internal set-config allow_tests 0     # deploy_check 的 allow_tests 一项
    dc exec backend bench --site rehearsal.smst.internal enable-scheduler
    dc exec backend bench --site rehearsal.smst.internal execute frappe.client.set_value \
        --kwargs '{"doctype":"System Settings","name":"System Settings","fieldname":"allow_error_traceback","value":0}'

（最后一条：出错时不把英文的 Traceback 显示给店员和顾客，`launch-plan.md` 2.7 第 9 条。）

### 3.3 然后

1. 浏览器打开站点（店里：在用的站点 `http://ury.lan`，另一个站点 `http://ury.lan:8081`；**演练时在 Windows 电脑上用 SSH 端口转发**，见下），用 Administrator 登录，走设置向导；
2. 按 **`site-import.md`** 导入数据（它的"步骤 1"就接在这里；文中的 `bench --site …` 在服务器上写成 `dc exec backend bench --site …`，要交互输入的命令用 `dc exec -it backend …`）；
3. QZ Tray、打印机、钱箱按设计 9.5 做实机设置。

**演练时在 Windows 电脑上看站点（SSH 端口转发）**【已读代码；浏览器部分待服务器】：服务器的 80 口只发布在店里网络和服务器自己（`127.0.0.1`），不对外开；演练时把它转到 Windows 电脑的 8080：

    ssh -N -L 8080:127.0.0.1:80 -i $env:USERPROFILE\.ssh\ury_server ury@<服务器地址>

- 输入密钥的密码后窗口停着没有输出，**这是正常的**；不要关，用完按 Ctrl+C。只在你的电脑上临时开 8080，不改服务器；提示 `address already in use` 就换 `8088`（网址里也改）。
- 浏览器打开 `http://drill.localhost:8080`（站点名是什么就用什么）。Chrome、Edge、Firefox 把 `*.localhost` 直接当回环地址，**不用改 hosts**。
- **同一个浏览器（同一个配置文件）里，同一个站点名一次只能登录一个账号**（登录状态按站点名存在同一份 Cookie 里，后登录的会顶掉前一个）。要同时用两个账号（例如收银员和服务员对照着测）：用不同的浏览器配置文件，或一个正常窗口加一个无痕窗口。窗口和账号混用时可能出现「無効なリクエスト」（H1～H3 第一次测试出现过一次，原因没有证实，见 `launch-plan.md` 第 30 项）。
- 为什么能行：nginx 只有一个 `server` 块，匹配 Host 时不看端口，而且给 Frappe 固定加 `X-Frappe-Site-Name: ${FRAPPE_SITE_NAME_HEADER}`（Frappe 优先用它；没有时 `get_site_name` 也会去掉端口）。实时推送（Socket.IO）走同一个口，不用另外转发 9000。
- 站点还没建时应看到 404；建好后跳到登录页。打不开时试 `http://127.0.0.1:8080`，或把转发写成 `-L 127.0.0.1:8080:127.0.0.1:80`。

**数据包的文件要先到服务器，再进容器**：服务器上登录的用户是 `ury`，导入命令在 `backend` 容器里执行，容器里看不到服务器的目录。路径是：Windows 电脑 → 服务器 `ury` 用户的目录 → 容器。

    # 1 服务器上：建只有自己能读的目录
    mkdir -m 700 ~/pack
    # 2 Windows PowerShell：拷到服务器
    scp -i $env:USERPROFILE\.ssh\ury_server .\shop.xlsx ury@<服务器地址>:pack/
    # 3 服务器上：拷进容器（容器里的目录是 /home/frappe/pack，site-import.md 的命令用这个路径），并让容器里的 frappe 用户能读
    docker cp ~/pack "$(dc ps -q backend)":/home/frappe/pack
    dc exec -u root backend chown -R frappe:frappe /home/frappe/pack
    dc exec backend ls -l /home/frappe/pack
    # 4 容器里导入（交互输入的选项要 -it）
    dc exec -it backend bench --site <站点> ury-datapack /home/frappe/pack/shop.xlsx --ask-qr-secret   # 先不带 --apply：看计划

用完**两处都要删**（先问负责人再执行；文件里有账号名单，要覆盖后删除）：

    dc exec backend sh -c 'find /home/frappe/pack -type f -exec shred -u {} + ; rm -rf /home/frappe/pack'
    shred -u ~/pack/* && rmdir ~/pack
    # Windows 电脑上的原文件另外自己处理（不放在仓库里，不放在云盘同步的目录里）

`docker cp` 会把文件原样复制，容器重建后 `/home/frappe/pack` 会消失，但**不要指望它**，用完就按上面删。【待服务器：`docker cp` 之后文件的属主和权限、`shred` 在容器里是否可用（没有就用 `rm`）】

初始密码文件写在容器里的 `sites/<站点>/private/`，取出来：`docker cp "$(dc ps -q backend)":/home/frappe/frappe-bench/sites/<站点>/private/initial-passwords-….txt .`，然后在容器里 `shred -u`。【待服务器：这几条在容器里的路径和权限】

**演练站点上的初始密码文件（2026-11-22 定的做法）：** 导入只在第一次生成它（再次导入不再生成，所以**不要在用完之前删**）。演练要用这几个账号在浏览器里登录检查，所以**检查做完之后再删**。读出密码只显示在你自己的终端里（不发聊天、不进文档、不截图）：

    dc exec backend sh -c 'cat sites/drill.localhost/private/initial-passwords-*.txt'      # 每行：邮箱、姓名、角色、初始密码（Tab 分隔）
    # 复制进密码管理器之后，清屏并清掉 tmux 的回滚缓冲区：
    clear; tmux clear-history

只要某一个人的：`dc exec backend sh -c 'grep drill-cashier sites/drill.localhost/private/initial-passwords-*.txt'`。检查做完后：`dc exec backend sh -c 'shred -u sites/drill.localhost/private/initial-passwords-*.txt'`（`shred` 在容器里能不能用没验证过；不行就 `rm`）。这个文件**不要进备份**：`bench backup` 默认不含 private 文件，不要加 `--with-private-files`。

### 3.4 站点刚建好时的备份：没有 `encryption_key` 是正常的（2026-11-22 实测）

在 `drill.localhost` 上建好站点、做了 3.2 的设置后第一次 `bench backup`（`dc exec backend bench --site drill.localhost backup`）：

| 看什么 | 结果 | 怎么判断 |
|---|---|---|
| 数据库备份 | `…-database.sql.gz` 约 1 MB，`gzip -t` 通过，里面 893 张 `CREATE TABLE` | 不是空的，也没有坏 |
| 配置备份 `…-site_config_backup.json` | 只有 `db_name`、`db_password`、`db_type`、`allow_tests` 四项；站点自己的 `site_config.json` 也一样 | **新站点没有 `encryption_key` 是正常的**，不是备份丢了东西 |
| 备份文件名里的时间 | 比日本时间早 3 小时 30 分（比 UTC 晚 5 小时 30 分，用的是印度时区） | 站点的时区还没设（Frappe 新站点的默认值），**设置向导把时区设成 `Asia/Tokyo` 之前，备份文件名里的时间不可信**；向导之后再做的备份才对 |

**要记住的几件事：**

1. **向导和导入数据之后，要再备份一次，并检查配置备份里有没有 `encryption_key`。** 判断：
   - 配置备份里有 `encryption_key` → 正常；
   - **库里已经有加密内容（`__Auth` 表里 `encrypted = 1` 的行，例如二维码密钥）却没有 `encryption_key` → 异常**，那些值解不开，不要往下走，先告诉负责人。
   - `deploy_check` 的 `encryption key` 一项就是这样判断的：没有密钥又没有加密值是 WARN，有加密值没有密钥是 FAIL（`ury/ury/api/deploy_check.py`，不用改）。
2. 备份用 `grep -c encryption_key <配置备份>` 数个数，**不要把文件内容显示出来**。
3. **配置备份里有站点数据库的密码（`db_password`），有了 `encryption_key` 之后还有它**：不进仓库、不贴聊天、不发邮件；传到 R2 只走加密途径（`operations.md` 第 2 节：打成一个包，用密码管理器里的备份密码加密，**没加密的文件不离开服务器**）。
4. 备份文件名里的时间，设了时区之后才可信。核对备份时间要看设置向导之后的那一次。
5. **`operations.md` 第 2 节第 1 条、`launch-plan.md` 2.6 里写的"配置备份里有 `encryption_key`"，对"刚建好的新站点"不成立**（有了加密内容之后才成立）。这两处我先不改，等你看过再定。
6. **Frappe 的 `bench backup` 会自动清理最旧的备份，本地的备份不是长期保管**（2026-11-23，在演练站点上观察到：做第 5 次备份后，`private/backups/` 里只剩 4 次，最早的一次不见了）。**读代码得到的规则**（`frappe/desk/page/backups/backups.py`、`frappe/hooks.py`）：
   - 保留数量是 **System Settings 的「Number of Backups」（`backup_limit`）**，字段说明就是"Older backups will be automatically deleted"；Frappe 出厂默认值在代码里是 3。**演练站点上的值已核对（2026-11-23）：3**，是从 `tabSingles` 读出来的已保存的值（不是代码默认值，字段是保存过的），和代码默认一致。**读法**（只读；Single 类型的设置存在 `tabSingles` 里，直接读表能分清"保存过的值"和"没存过、显示默认值"）：

         dc exec backend bench --site drill.localhost execute frappe.db.sql --args '["select field, value from tabSingles where doctype=\"System Settings\" and field=\"backup_limit\""]'

     预期输出 `[["backup_limit", "3"]]`（两列：字段名、值，**演练站点上的实测输出**）；空列表 `[]` 一般表示这个字段没有保存过（此时用的是代码默认值；这一点我没有在没保存过的站点上试过）。（`bench execute` 找不到 `frappe.db.sql` 这个路径时会退回到直接求值，所以能用。**这条命令和输出在演练站点上实际跑过（2026-11-23）。**）
   - 清理由调度器的 `hourly_maintenance` 任务 `delete_downloadable_backups` 做（**每小时一次，所以定时任务必须是开着的**）：把 `private/backups/` 里的文件按文件名里 `-<站点名>` 之前的时间戳分成一套一套（一次备份的数据库、配置、文件备份是一套），按最新文件的时间排序，**保留最新的 `backup_limit` 套，其余套的所有文件全部删除**。
   - 因为是每小时清一次，两次清理之间本地可以多于 `backup_limit` 套。**已核对：** 演练站点的 `backup_limit` 是 3，而我们看到的是"做第 5 次备份后只剩 4 套，最早的一套不见了"，这与"每小时清一次、保留 3 套"**一致**（清理发生在第 4、第 5 次备份之前的某个整点，再做了新的备份，所以多出一套；刚做完备份、还没到下一个整点时本地会比 3 套多）。**仍然没有核对（待观察）：** 整点清理之后本地确实降到 3 套。要看的话：做完备份后记下 `ls private/backups/` 里有几套，等过了下一个整点（日本时间）再数一次，应该降到 3 套；定时任务是开着的（`scheduler status`）。在看到之前，这一条是"按代码和一次观察推出来的"，不是验证过的。
   - **这意味着**：容器里的 `private/backups/` 只是中转，不是保管的地方，而且它在 `sites` 卷里，卷丢了备份也跟着丢。导入数据包时自动做的备份、手工做的备份，**几次之后就会被清掉**。真正长期保管的是 `backup.sh` 做的加密备份（服务器 `/var/backups/ury`，14 天）和 **R2（异地，90 天）**，见第 7 节。**要保留某次备份（比如做危险的操作之前的那次），做完立刻把那一套文件拷出来**，不要放在 `private/backups/` 里等。
   - 演练站点上最早的几套备份（建站后第一次备份、文件名是印度时区时间的那几套）现在还在不在：**推断可能已被清掉，没有核对过文件**。
   - 不要为了留住备份去调大 `backup_limit`：那只是让卷里多放几套，不解决"卷丢了"的问题。

### 3.5 正式站点建站时的向导注意事项（2026-11-22，演练站点 `drill.localhost` 走了一遍）

分三类写：**在演练站点上真正做过、看到结果的**；**读了代码、没有做过的**；**和预想不一样的**。正式站点建站前先读这一节。

**A. 演练站点上验证过的**（浏览器里做的，结果从站点读回）

| 项 | 做法和结果 |
|---|---|
| 第 1 页 | 语言「日本語」、国 Japan（时区、币种、会计年度自动填）、安装类型选最小（minimal）、**不开**「示例数据」。做完读回：时区 `Asia/Tokyo`、语言 `ja`、国家 `Japan` |
| Branch Details | 分店名默认是空的，要自己填（演练填「練習店」）；登録番号留空可以通过；发票前缀保持 `INV-`；外卖应用的开关关闭。做完读回：Branch 只有一条「練習店」 |
| 餐厅名 | **向导不让填，由公司名生成**（读代码 `business_setup.py` 的 `restaurant_name = default_company`，演练站点上读回：URY Restaurant 只有一条，名字就是公司名「<公司名>（練習）」，所属分店「練習店」）。**数据包「店舗」页的餐厅名要和它完全一致**（全角括号也一样） |
| Rooms 页 | 默认值是房间「Main Dining」、桌子数 4；页面上没有删除按钮，也没写可以留空。**保持默认提交**，结果生成：房间 Main Dining、桌子 MD-01 到 MD-04（每张 4 座） |
| Menu 页 | 默认有几个菜（Pizza、Burger 等）。**最后一行没有垃圾桶，删不到空**，所以向导**一定会**建一个菜品和一个叫 `Default Menu` 的菜单。演练站点上留下：菜品「練習品」（价格 100，分类 Beverages，种类「食品」）和 `Default Menu`；它们是餐厅的 `active_menu`，直到数据包导入把它换掉 |
| Payments 页 | 向导生成了 4 种支付方式：現金、クレジットカード、PayPay、楽天ペイ（数据包不碰支付方式，不冲突） |
| Staff Accounts 页 | 默认有一行 `cashier@example.com`（随机密码）。**三栏都清空后点 Launch，成功**。读回：站点上只有 Administrator 和 Guest，没有 `cashier@example.com`，**没有账号被建出来** |
| 导入数据包（E 步） | 假数据包（虚构的名字，不进仓库）：先不带 `--apply` 看计划，确认后 `--apply`：`取り込みました`，新账号 3 个；导入后自动跑的 `deploy_check` 是 **0 failed, 6 warnings**。其中 `dishes without a kitchen` 是 OK，**没有**我原来预测的「練習品 has no kitchen」FAIL（原因见下）。已知的两条 WARN：`dishes not for self ordering` 列出 8 个加料；`test leftovers` 提示 `drill-*@example.test` 是测试账号（演练站点上预期） |
| 选打印机（用命令） | POS Profile「練習店」页面上找不到「Receipt Printer」栏（原因见下面「已知问题」）。改用命令设置：`custom_receipt_printer` 读回是打印机「レジ」，`deploy_check` 的 `receipt printer` 变成 OK（剩 5 条 WARN） |

**B. 只读了代码、没有在演练站点上做过的**（正式站点用之前先找地方试）

| 项 | 代码里的情况 | 状态 |
|---|---|---|
| Rooms 页把默认房间**改名**成真实的第一个房间名，桌子数设 **0**（缩小时有确认框） | `RoomSection.tsx`、`ConfigureContext.tsx` 里有改名和 0 的处理，应该能避免留下 Main Dining 和 MD 桌子 | **没有试过**，也不知道提交时 0 张桌子行不行 |
| Tables 页逐张删桌子 | 代码里有 `deleteTable` | 没有试过 |
| 导入之后在 Desk 里删 MD-01 到 04 和 Main Dining | 要先把餐厅的 `default_room` 改成别的房间，否则链接检查会拒绝删除；`ury_table.py` 没有额外的删除钩子 | 没有试过；正式站点上桌子可能已有订单，**不要事后删** |
| 停用 `Default Menu`（Desk 里 `enabled` 改 0），让演练站点上多余的一个菜单不再出现 | 不是为了消除 `deploy_check` 的 FAIL：见下面 A 表「导入数据包」一行，向导的菜品本来就有厨房，没有 FAIL。停用只是整理，**可做可不做** | 没有试过 |

**C. 和预想不一样的**

- 我原来以为 Menu 页能删到空、Payments 页只有「現金」、餐厅名可以自己定：都不对。菜单删不到空，支付方式默认是 4 种，餐厅名取自公司名。
- **我原来预测导入后会有「練習品 has no kitchen」的 FAIL：错了。** 向导建的菜品放在细分类「料理・ドリンク」（`jp_tax.py` 的 `MENU_KIND_GROUPS`；「食品」只是它的上级分类，我当时把两者当成同一个），而向导同时建了生产单位「Kitchen - 分店名」，管的就是这三个细分类（`business_setup.py` 里的 `kitchen_groups`）。`items_without_kitchen` 是精确匹配，所以向导的菜品有厨房。**待决事项（正式站点）**：向导会建 `Kitchen - 分店名`（管「料理・ドリンク」「お酒」「物販・その他」三个细分类），数据包又建一个厨房（演练站点上是「練習厨房」），所以演练站点上有两个厨房；向导留下的菜品走前者，数据包的菜走后者。**正式站点要先决定厨房屏幕看哪一个，并核对菜品到底走哪个厨房**（见 `launch-plan.md` 第 21 项）。
- **正式站点上线前，`test leftovers` 必须是 0**：它把名字含 `test` 或以 `@example.com` 结尾的启用账号当成测试账号（`deploy_check.py` 的 `_check_leftovers`）。演练站点的 `drill-*@example.test` 会触发它，是预期的；正式站点的账号不能用这样的名字，上线前这一项不能有。
- `dishes not for self ordering` 列出加料是预期的：数据包给每个加料商品都设了「不在顾客点餐的格子里显示」（`importer.py:198` 的 `self_order: False`，设计见 `data-pack.md`），顾客是在选菜的对话框里选加料。数据包里不需要为它设置什么，要是 WARN 里出现的不是加料，才要看。
- 所以正式站点的菜单页要先想好：留下的那个菜品叫什么（它会真的存在于站点里，并在 `Default Menu` 里）；建议用一个一看就知道是占位的名字，导入数据包后把 `Default Menu` 停用（或按 B 表的办法清理）。

**已知问题：POS Profile 上的「Receipt Printer」栏在折叠区块里（2026-11-23，临时说明）**

- **现象**：POS Profile 的表单里，「Printer Info」区块里只有旧的「プリンター設定」表格和「QZ Print」勾选框，**找不到「Receipt Printer」栏**，页面上搜 Receipt、レシート、領収也搜不到。
- **原因**（读 Frappe 的 `meta.py` 的排序，并在 `ury.localhost` 上读了实际字段顺序）：`custom_receipt_printer` 和「URY pos restrictions」区块（`section_break_tjhrm`）的 `insert_after` **都是 `qz_host`**。Frappe 把后者后面那一长串字段都插在各自前一个字段的紧后面，于是把 `custom_receipt_printer` 一路挤到整串字段的末尾，落在可折叠的「**Multiple Cashier Configuration**」区块里，紧跟「Enable Multiple Cashier」。可折叠的区块默认是折叠的，内容隐藏，所以搜不到。它**没有**显示条件（`depends_on` 为空），**不需要**勾 QZ Print。每个用同一份 fixture 的站点都一样。（`drill.localhost` 上的字段顺序没有用脚本读过，是根据 dev 站点和相同的 fixture 推断的；字段本身和值在 `drill.localhost` 上都读到了。）
- **办法一（界面）**：打开 POS Profile，往下拉到「**Multiple Cashier Configuration**」的标题，**点一下展开**，选「Receipt Printer」，保存。
- **办法二（命令）**，要先有 URY Receipt Printer 的记录（Link 会校验）。日文名用 `\u` 转义写，避免终端乱码（`\u30ec\u30b8` 是「レジ」，`\u7df4\u7fd2\u5e97` 是「練習店」，`bench execute` 的 `--kwargs` 能识别，在 `ury.localhost` 上用只读的 `get_value` 试过）：

        # 设置（写：POS Profile 的一个字段；命令跑完自动提交）
        dc exec backend bench --site drill.localhost execute frappe.client.set_value --kwargs '{"doctype":"POS Profile","name":"\u7df4\u7fd2\u5e97","fieldname":"custom_receipt_printer","value":"\u30ec\u30b8"}'
        # 读回（只读）
        dc exec backend bench --site drill.localhost execute frappe.client.get_value --kwargs '{"doctype":"POS Profile","filters":"\u7df4\u7fd2\u5e97","fieldname":"custom_receipt_printer"}'

  `set_value` 的最后是 `doc.save()`（读 `frappe/client.py`），和界面上点 Save 走同一条路：ERPNext 的校验和 URY 的 `validate` 钩子（`ury_pos_profile.py`）都会运行。**差别：** ① **用命令设置，看不到登録番号的橙色提示**（Company 的 Tax ID 不是 T 加 13 位数字时，界面保存会弹「Company … has no valid invoice registration number」，命令里这条消息不会出现在终端；校验失败的错误仍会显示）；② 命令会把整个 POS Profile 打印出来（很长，没有密码）。
- **验证过的**：在 `drill.localhost` 上用办法二设置后，读回是「レジ」，`deploy_check` 的 `receipt printer` 变成 OK（这个检查只验证设置本身，不连打印机）。
- **要修的**：把字段排回「Printer Info」，见 `launch-plan.md` 第 25 项。

**正式站点建站时的顺序（现在能确定的部分）：** 1 第 1 页按 A 表；2 Branch Details 填真实的分店名（和数据包「店舗」页同一拼写）；3 公司名就是餐厅名，写数据包前先记下来；4 Rooms / Tables / Menu / Payments 按 A 表（保持默认，或先在别的站点试过 B 表再用）；5 Staff Accounts 清空（账号由数据包创建）；6 做完读回时区、语言、国家、分店、餐厅，再备份一次并检查 `encryption_key`（3.4）。

---

## 4. nginx

用 frappe_docker 镜像里的 nginx，只换模板：`deploy/nginx-template.conf`（挂载在 `compose.ury.yaml` 里）。它是 frappe_docker 模板（提交 `fbf76ed`）的副本，只有五处改动，都标了 `ury:`：

1. **ury 的构建文件长缓存**：`/assets/ury/(order|pos|mosaic|ury)/assets/` 下的文件名带哈希，`Cache-Control: public, max-age=31536000, immutable`；并重新 `include` 安全头（nginx 的规则：有自己的 `add_header` 的 `location` 不继承上一层的）。设计 9.2.1。
2. **访问日志带耗时**（`rt=<秒>`）：`health.sh` 用它统计下单用了多久（`operations.md` 第 5 节）。
3. **发给后台前清掉 `X-Forwarded-Ssl` 和 `X-Forwarded-Protocol`**（2026-11-29）：后台也把这两个头当作“是不是 https”的依据（见 5.5），只让 `X-Forwarded-Proto` 说了算。客户端发来互相矛盾的值时，后台会回 400。店内入口发给后台的请求不会被当成来自公开入口（4.2）。
4. **`/socket.io` 的 `Origin`**（2026-12-01）：浏览器带来的原样传给实时服务；请求没带时（浏览器对本站地址的 GET 不带），用访问的地址拼出来。这样用店内地址、别的名字或端口转发打开画面，实时推送都能连上（4.1）。
5. **公开入口的第二个 `server` 块**（8082，2026-12-01）：Tunnel 连的端口，只给顾客点餐用，只发布在服务器本机（4.2）。

模板里本来就有、不用改的【已读代码】：

| 需要的 | 模板里的做法 |
|---|---|
| `/socket.io` 转发 | 有，转到 `websocket:9000`，带 `Upgrade` 头（`Origin` 一行是我们改的，上面第 4 条） |
| `X-Forwarded-Proto` | 上游带了 `https` 就原样传给后台（`map $http_x_forwarded_proto`），否则用 `$scheme`。设计 9.2 第 5 项担心的"被覆盖"**不成立**。**但只传到不够**：后台的 gunicorn 要信任 nginx 才会采用它（5.5） |
| 站点识别 | `X-Frappe-Site-Name: ${FRAPPE_SITE_NAME_HEADER}`，我们填站点名，所以不管浏览器用 `ury.lan` 还是 `order.smst.app`，应答的都是那个站点 |
| 真实 IP | `set_real_ip_from` / `real_ip_header`，由 `.env` 的 `UPSTREAM_REAL_IP_*` 填 |

**验证**【待服务器】（设计 9.2.1 的 curl，原样可用）：

    H=http://ury.lan
    for p in /order/ /pos /mosaic/x "/api/method/ury.ury.api.self_ordering.get_customer_menu?session=x"; do
      echo "== $p"; curl -s -o /dev/null -D - "$H$p" | grep -iE '^(HTTP|cache-control)'; done        # 都是 no-store
    JS=$(curl -s "$H/order/" | grep -o '/assets/ury/order/assets/[^"]*\.js' | head -1)
    curl -s -o /dev/null -D - "$H$JS" | grep -iE '^(HTTP|cache-control|x-content-type|strict-transport)'   # 长缓存，安全头还在
    dc logs --tail 3 frontend            # 每行末尾有 rt=0.0xx

**改了模板之后**：`dc up -d --force-recreate frontend frontend-staging`（模板在容器启动时展开，改了文件不重建容器不生效）。

### 4.0 打标签前的事前试验：用临时 nginx 容器试新模板【2026-12-01 实服务器确认过】

**结果（2026-12-01，排练服务器上的真 nginx；试的是提交 `cefb979` 里的模板，哈希 `15050ea32c12a88a7797c3a4b214fea7f5bd700ab3c5b54894a7f210d9551b4a`）：**

| 请求 | 新模板 | 对照：现在的（旧）模板 |
|---|---|---|
| 有 `Origin`（和访问地址一致） | 过了 `Origin` 检查（没带登录信息，停在下一步） | `Invalid origin` |
| 没有 `Origin` | 同上 | `Invalid origin` |
| 别的网站的 `Origin` | `Invalid origin` | `Invalid origin` |

经临时容器访问后台正常。

**清理和现有服务（2026-12-01 确认）：** `ury-origin-test` 已删除（不存在）；8090 没有被占用；模板临时文件和记录文件已删除；经现有入口的 `ping` 正常。第 13 步的启动时间快照比对**没能做**（记录文件已经先删掉了），改看各容器的运行时长：业务服务 7 个约 30 小时（从 11/30 换镜像起），两个 redis 和数据库约 2 天。当天没有重启过。

**什么时候要重做：** 这次确认的是当时那一版模板。打标签前模板里的 `/socket.io` 部分、`map` 或 `server` 块再有改动（例如加公开入口的 `server` 块），要用**最后的版本**重做一遍。第 5 步核对的哈希和结果记在一起，才知道试过的是哪一版。

目的：打标签**之前**，用服务器上真的 nginx（和现在入口容器同一个镜像）跑新模板，确认 4.1 的三种请求。**正在运行的服务和设置不改**：另起一个名字固定的临时容器 `ury-origin-test`，只发布到服务器本机的 8090；它接入同一个 Docker 网络，访问现有的 `backend` 和 `websocket`。

位置：除第 4 步外都在服务器（同一个 SSH 窗口，变量在第 6 步之后一直要用）。合计约 15～20 分钟【估计】。

| 步 | 做什么 | 读 / 写 | 时间 | 预期 | 停止条件 |
|---|---|---|---|---|---|
| 1 | 记下现在各容器的启动时间 | 写：`ury` 用户目录里一个临时文件 | 1 分 | 显示行数（和运行中的容器数一致） | `dc ps` 里已经有服务不是运行状态 |
| 2 | 看可用内存 | 读 | 1 分 | 一个数字，≥ 500（MB） | 小于 500 |
| 3 | 确认 8090 和容器名没被占用 | 读 | 1 分 | `0`、`0` | 任何一个不是 `0`（换端口前先商量；同名容器先弄清是什么，不要直接删） |
| 4 | 把新模板从开发电脑传到服务器 | 写：`ury` 用户目录里一个文件 | 3 分 | 传输完成 | 传输报错 |
| 5 | 核对文件内容 | 读（改这个临时文件的权限） | 1 分 | 哈希和开发机的一致 | 不一致（不要往下做） |
| 6 | 取镜像、网络、站点名 | 读 | 1 分 | `img=ok net=ok site=<在用站点>` | 任何一项是空的 |
| 7 | 起临时容器 | 写：多一个容器（和它的匿名卷） | 1 分 | 一串容器 ID | 命令报错 |
| 8 | 看它在运行、配置通过 | 读 | 1 分 | `running`；`syntax is ok`、`test is successful` | 不是 `running`，或没有这两行 |
| 9 | 经临时容器访问后台 | 读 | 1 分 | `1` | `0` |
| 10 | 三种握手请求 | 读（不带登录信息） | 3 分 | 见下面的表 | 任何一条不同或没有输出 |
| 11 | （对照，可选）同一做法换成现在的旧模板 | 写：换一个临时容器 | 3 分 | 三条都是 `Invalid origin` | `/opt/ury/app` 已经检出到新版本（那样就不是旧模板，跳过这一步）；其余同第 7、8 步 |
| 12 | 删除临时容器和临时文件 | 写：删除本节新建的东西 | 2 分 | 见命令后的预期 | — |
| 13 | 确认现有服务没有变化 | 读 | 2 分 | `unchanged`；`0`、`0`；`1` | 出现差异行：回报，不要自己重启任何东西 |

    # 1
    docker inspect -f '{{.Name}} {{.State.StartedAt}}' $(docker ps -q) | sort > ~/origin-pretest-before.txt; wc -l < ~/origin-pretest-before.txt

    # 2
    free -m | awk '/^Mem:/ {print $7}'

    # 3（第一个数：监听 8090 的个数；第二个数：同名容器的个数）
    ss -ltn | awk '{print $4}' | grep -c ':8090$'
    docker ps -a --format '{{.Names}}' | grep -cx ury-origin-test

第 4 步（Windows PowerShell，在放着开发机 `deploy/nginx-template.conf` 副本的目录里。**不需要推送**，直接传文件）：

    scp -i $env:USERPROFILE\.ssh\ury_server .\nginx-template.conf ury@<服务器地址>:nginx-new.conf

    # 5（哈希要和开发机上 sha256sum deploy/nginx-template.conf 的值一致）
    chmod 644 ~/nginx-new.conf; sha256sum ~/nginx-new.conf | cut -c1-64

    # 6
    IMG=$(docker inspect --format '{{.Config.Image}}' "$(dc ps -q frontend)")
    NET=$(docker inspect --format '{{range $k, $v := .NetworkSettings.Networks}}{{println $k}}{{end}}' "$(dc ps -q backend)" | head -n 1)
    SITE=$(sed -n 's/^ACTIVE_SITE=//p' /opt/ury/frappe_docker/.env | tail -n 1 | tr -d ' "\r')
    echo "img=${IMG:+ok} net=${NET:+ok} site=$SITE"

    # 7（跳过镜像的总入口脚本，只跑 nginx 的启动脚本；不挂载 sites 卷）
    docker run -d --name ury-origin-test --network "$NET" -p 127.0.0.1:8090:8080 --memory 128m \
      -e BACKEND=backend:8000 -e SOCKETIO=websocket:9000 -e FRAPPE_SITE_NAME_HEADER="$SITE" \
      -v "$HOME/nginx-new.conf:/templates/nginx/frappe.conf.template:ro" \
      --entrypoint nginx-entrypoint.sh "$IMG"

    # 8
    sleep 3; docker inspect -f '{{.State.Status}}' ury-origin-test
    docker exec ury-origin-test nginx -t

    # 9
    curl -s http://127.0.0.1:8090/api/method/ping | grep -c pong

    # 10（只输出实时服务的一句话）
    probe() {  # $1 = 要带的 Origin，空字符串 = 不带
      local u="http://127.0.0.1:8090/socket.io/?EIO=4&transport=polling" sid
      sid=$(curl -s ${1:+-H "Origin: $1"} "$u" | sed -n 's/.*"sid":"\([^"]*\)".*/\1/p')
      curl -s -o /dev/null ${1:+-H "Origin: $1"} -H 'Content-Type: text/plain;charset=UTF-8' --data-binary "40/$SITE," "$u&sid=$sid"
      curl -s ${1:+-H "Origin: $1"} "$u&sid=$sid" | grep -o '"message":"[^"]*"'
    }
    probe http://127.0.0.1:8090     # 1 有 Origin（和访问地址一致）
    probe ""                        # 2 没有 Origin
    probe http://other.example      # 3 别的网站的 Origin

| # | 预期 |
|---|---|
| 1、2 | `"message":"Missing cookie and authorization header. …"`（过了 `Origin` 检查） |
| 3 | `"message":"Invalid origin"` |

    # 11（可选对照）：删掉临时容器，用服务器现在的旧模板（只读挂载）再起一次，再发同样的三种请求
    # 先确认检出还是旧版本：下面这条应当没有输出（有 ury_socket_origin 就说明模板已经是新的，跳过本步）
    grep ury_socket_origin /opt/ury/app/deploy/nginx-template.conf
    docker rm -f -v ury-origin-test
    docker run -d --name ury-origin-test --network "$NET" -p 127.0.0.1:8090:8080 --memory 128m \
      -e BACKEND=backend:8000 -e SOCKETIO=websocket:9000 -e FRAPPE_SITE_NAME_HEADER="$SITE" \
      -v /opt/ury/app/deploy/nginx-template.conf:/templates/nginx/frappe.conf.template:ro \
      --entrypoint nginx-entrypoint.sh "$IMG"
    sleep 3
    probe http://127.0.0.1:8090     # 三条都应是 Invalid origin
    probe ""
    probe http://other.example

    # 12（-v 只删这个容器自己的匿名卷）
    docker rm -f -v ury-origin-test
    rm ~/nginx-new.conf

    # 13
    docker inspect -f '{{.Name}} {{.State.StartedAt}}' $(docker ps -q) | sort | diff ~/origin-pretest-before.txt - && echo unchanged
    ss -ltn | awk '{print $4}' | grep -c ':8090$'; docker ps -a --format '{{.Names}}' | grep -cx ury-origin-test
    curl -s http://127.0.0.1/api/method/ping | grep -c pong
    rm ~/origin-pretest-before.txt     # 只在前面都符合预期时删：比对做完之前不要删

**快照比对做不了时的代替办法**（例如记录文件已经删掉）：看各容器已经运行了多久。**不应有任何一个比今天的试验开始得晚**（运行时长比“试验开始到现在”短 = 试验开始以后重启过）。有这样的容器就回报，不要自己重启任何东西。

    docker ps --format '{{.Names}}  {{.Status}}'

这个办法只能看出有没有重启过，不如启动时间比对精确。

#### ⛔ 中途失败时怎么停（只在上面某一步不符合预期时执行）

    # 只看错误行，地址隐藏
    docker logs ury-origin-test 2>&1 | grep -iE 'emerg|\[error\]' | tail -n 5 | sed -E 's/([0-9]{1,3}\.){3}[0-9]{1,3}/<ip>/g'
    # 停掉并删除临时容器
    docker rm -f -v ury-origin-test

然后做第 13 步确认现有服务没有变化，把结果报回来。**只操作 `ury-origin-test` 这一个名字**；不要对 `dc` 管理的容器做 `stop`、`restart`、`up`。

**公开入口的 `server` 块（模板里有第二个块时，第 7 步多发布一个端口）：** `docker run` 里加 `-p 127.0.0.1:8091:8082`（先照第 3 步确认 8091 没被占用）。下面只能验证 nginx 自己的规则，应全部是 404：

    for p in /socket.io/ /protected/x /assets/frappe/images/frappe-favicon.svg /files/x.svg; do curl -s -o /dev/null -w '%{http_code}\n' "http://127.0.0.1:8091$p"; done

**正在运行的后台还是旧镜像时，经 8091 发给后台的请求没有任何限制**（限制在新镜像的后台里），所以这时不要用它判断限制是否生效，试完立刻按第 12 步删掉。限制本身在部署后按 4.2 确认。

**这个试验不能代替的：** 带登录的连接、浏览器里的 `connected: true`、提示音和换桌后的显示（切换后按 4.1 做实机确认）。临时容器的日志里有地址，不要贴出来。

### 4.1 实时推送的 `Origin`：切换、确认、回滚【真 nginx 上的三种请求 2026-12-01 已在临时容器确认（4.0）；切换本身和实机确认待服务器】

实时服务比较 `Origin` 和 `Host` 的主机名（`frappe/realtime/middlewares/authenticate.js`），不一致时回 `Invalid origin`。

**切换前（在服务器上）**

1. 确认 2.7 的设置还在（实时服务靠它回头问 web 服务器，不靠 `Origin`）。预期两行：`"webserver_host": "backend"`、`"webserver_port": 8000`。

        dc exec backend grep -E '"webserver_(host|port)"' sites/common_site_config.json

2. 记下现在的版本（回滚要用）：`git -C /opt/ury/app rev-parse --short HEAD`
3. 用临时容器对**新模板**做 `nginx -t`。不碰正在运行的容器。`<新标签>` 是要部署的标签（先 `fetch`，不用先 `checkout`）。

        # 把新版模板取到一个单独的文件
        git -C /opt/ury/app show <新标签>:deploy/nginx-template.conf > ~/nginx-new.conf
        # 现在入口容器用的镜像
        IMG=$(docker inspect --format '{{.Config.Image}}' "$(dc ps -q frontend)")
        # 在临时容器里按启动脚本展开模板，最后一步从启动 nginx 换成只检查配置
        docker run --rm --entrypoint bash -v "$HOME/nginx-new.conf:/templates/nginx/frappe.conf.template:ro" \
          -e BACKEND=127.0.0.1:8000 -e SOCKETIO=127.0.0.1:9000 -e FRAPPE_SITE_NAME_HEADER=check.localhost "$IMG" \
          -c 'sed "s/^nginx -g .*/nginx -t/" "$(command -v nginx-entrypoint.sh)" > /tmp/check.sh && grep -qx "nginx -t" /tmp/check.sh && bash /tmp/check.sh'

    预期：`syntax is ok` 和 `test is successful`。**没有这两行就停下，不切换。**

**切换**：新模板随 `/opt/ury/app` 的检出一起到位；入口容器重建后才生效。和换镜像一起做时按 2.4 之后的更新步骤；只换模板时：

    dc up -d --force-recreate frontend frontend-staging

中断：入口容器重建期间所有画面打不开，**按 1～2 分钟安排【估计，没有实测】**，闭店时做。换完 `dc ps` 两个入口容器都在运行。

**切换后：三种请求（在服务器本机运行，只读）。** 用 `127.0.0.1` 访问，正好是“访问地址和站点名不同”的情况。`<在用站点>` 换成 `ACTIVE_SITE` 的值。命令只输出实时服务的一句话。

    SITE=<在用站点>
    probe() {  # $1 = 要带的 Origin，空字符串 = 不带
      local u="http://127.0.0.1/socket.io/?EIO=4&transport=polling" sid
      sid=$(curl -s ${1:+-H "Origin: $1"} "$u" | sed -n 's/.*"sid":"\([^"]*\)".*/\1/p')
      curl -s -o /dev/null ${1:+-H "Origin: $1"} -H 'Content-Type: text/plain;charset=UTF-8' --data-binary "40/$SITE," "$u&sid=$sid"
      curl -s ${1:+-H "Origin: $1"} "$u&sid=$sid" | grep -o '"message":"[^"]*"'
    }
    probe http://127.0.0.1        # 1 和访问地址一致的 Origin
    probe ""                      # 2 不带 Origin
    probe http://other.example    # 3 别的网站的 Origin

| # | 预期（新模板） | 意思 |
|---|---|---|
| 1 | `Missing cookie and authorization header. …` | 过了 `Origin` 检查（命令没带登录信息，所以停在下一步） |
| 2 | 同上 | 同上 |
| 3 | `Invalid origin` | 别的网站的请求被拒绝 |

旧模板下这三条都是 `Invalid origin`（2026-12-01 用临时容器确认，4.0），切换前跑一遍可以做对照。任何一条和预期不同，或什么都没输出，就停下。

**公开入口再确认一次**：`/socket.io` 由 5.3 的规则 ① 挡在 Cloudflare（模板本身不区分入口）。切换后，在**已经通过 Access** 的手机浏览器里打开 `https://<公開ホスト名>/socket.io/?EIO=4&transport=polling`。预期：Cloudflare 的拦截页面。**出现带 `sid` 的一行文字 = 没挡住，停下**。没通过 Access 时只会看到登录页，不能当作确认。只记录“挡住 / 没挡住”，不抄网址。以后放宽 Access 时再确认一次。

**实机确认**：店内设备用 IP 地址打开收银台和厨房画面，Console 里实时连接是 `connected: true`、没有 `Invalid origin`；服务员下单，厨房画面不刷新就出现并响提示音；换桌后厨房画面上的桌号有没有跟着变。**这几项通过之前，不把“新单有提示音”“换桌后的显示”当作已确认的事实写进说明。**

#### ⛔ 回滚（只在切换后确认不通过时执行）

**只换回旧镜像，模板不会跟着回去**：模板来自 `/opt/ury/app`，要单独换回，并重建入口容器。

    # <旧版本> = 切换前第 2 步记下的值
    git -C /opt/ury/app checkout <旧版本> -- deploy/nginx-template.conf
    dc up -d --force-recreate frontend frontend-staging

- 如果是和镜像一起整体回滚，并且已经把 `/opt/ury/app` 检出到 `<旧版本>`，第一条不用做，**第二条仍要做**。
- 只换回这一个文件后，检出里会有一处改动。下次更新前先还原：`git -C /opt/ury/app checkout HEAD -- deploy/nginx-template.conf`
- 回滚后重做上面的三种请求（回到旧行为），并确认收银台能打开。同样中断 1～2 分钟【估计】。

### 4.2 公开入口（8082）：只给顾客点餐用【已读代码；开发机上用同样启动参数的 gunicorn 做过真实请求测试；nginx、compose 和服务器部分待服务器】

Tunnel 连的端口。**只发布在服务器本机**（`127.0.0.1:8082`），只开给“在用的站点”。店内的 80、8081 照旧。

| 层 | 做什么 |
|---|---|
| nginx（模板的第二个 `server` 块） | 自己发的静态文件只有点餐页的构建文件和商品图片（`png/jpg/jpeg/gif/webp`）；`/socket.io`、`/protected/` 是 404；其余都发给后台，后台能分出请求来自哪个入口 |
| 后台（`ury/public_gate.py`） | compose 把镜像 `start.sh` 里的 `frappe.app:application` 换成 `ury.public_gate:application`，其他启动参数不变。公开入口的请求只放行点餐页和清单里的接口（`ury/public_entrance.py`），其余返回 404 |
| 监控（`health.sh record`） | 每小时经 8082 发一次应当被拒绝的请求：被执行了就发邮件“公开入口的限制没有生效”，端口没应答发“公开入口连不上”。暂时不查：`/etc/ury/deploy.conf` 里写 `CHECK_PUBLIC=0` |

**镜像和 `/opt/ury/app` 必须一起换、一起回滚。** 启动命令和模板在 `/opt/ury/app`，入口模块在镜像里。只换了文件、镜像还是旧的时候执行 `dc up -d`，**后台起不来**（整个店内系统不能用）。所以 `/opt/ury/app` 检出到新版本之后、`update.sh` 之前，不要做别的 `dc up`。构建完用临时容器确认镜像里有这个模块（预期 `ok`）：

    docker run --rm --entrypoint sh ury:<新标签> -c 'test -f /home/frappe/frappe-bench/apps/ury/ury/public_gate.py && echo ok'

**部署后的确认（Tunnel 改指向之前；这时 Tunnel 仍指向 80，Access 保持）。** 都在服务器上，只读，只输出状态码和个数。

    # 1 只在本机监听：第一个数是 127.0.0.1:8082 的个数（应为 1），第二个是其他地址上 8082 的个数（应为 0）
    ss -ltn | awk '{print $4}' | grep -cx '127.0.0.1:8082'; ss -ltn | awk '{print $4}' | grep ':8082$' | grep -vcx '127.0.0.1:8082'

    # 2 后台加载的是带限制的入口（应为大于 0 的数，另一个应为 0）
    dc exec -T backend sh -c 'cat /proc/[0-9]*/cmdline | tr "\0" "\n" | grep -cx "ury.public_gate:application"'
    dc exec -T backend sh -c 'cat /proc/[0-9]*/cmdline | tr "\0" "\n" | grep -cx "frappe.app:application"'

    # 3 公开入口：每行一个状态码
    code() { curl -s -o /dev/null -w '%{http_code}' "$@"; echo; }
    P=http://127.0.0.1:8082
    code $P/order                                  # 200
    code $P/api/method/ping                        # 404
    code $P/api/method/login                       # 404
    code $P/pos                                    # 404
    code $P/socket.io/                             # 404
    code $P/assets/frappe/images/frappe-favicon.svg  # 404
    code "$P/api/method/ury.ury.api.self_ordering.get_customer_menu?session=x"   # 403（能进到后台，凭据无效）

    # 4 店内入口照旧（应为 1）
    curl -s http://127.0.0.1/api/method/ping | grep -c pong

    # 5 监控读得对（应有一行 public: code=404 answered=0）
    sudo /opt/ury/app/deploy/health.sh record; sudo grep '^public:' "/var/log/ury/health-$(date +%F).log" | tail -n 1

另外：收银台登录、下单、厨房画面、打印机「テスト印刷」照常；重启服务器后第 1～4 条再做一次。**任何一条和预期不同就停下，Tunnel 不改指向。**

**Tunnel 改指向**：上面全部通过后，在 Cloudflare 把公共主机名的 Service 从 `localhost:80` 改成 `localhost:8082`（Access 保持），然后在手机上重做 5.5。以后切换站点（12/19）仍然只改 `.env`，8082 跟着 `ACTIVE_SITE`。

#### ⛔ 回滚（只在部署后确认不通过时执行；顺序固定）

1. **先让公网安全：** Cloudflare 的 Service 改回 `localhost:80`（**Access 必须开着**）；拿不准就先 `sudo systemctl stop cloudflared`。
2. `.env` 的 `CUSTOM_TAG` 改回旧标签，**同时**把 `/opt/ury/app` 检出回旧标签（两样一起，中间不要 `dc up`）。
3. `dc up -d`，再 `dc up -d --force-recreate frontend frontend-staging`；确认各站点维护模式已关。
4. 回滚后**不能去掉 Access**。旧的 `health.sh` 随第 2 步一起回来。
5. 如果这次带了数据库结构改动，还要按 `operations.md`「更新失败时」还原备份。

---

## 5. Cloudflare Tunnel（顾客的手机 → 店里的服务器）

域名 `smst.app` 已在 Cloudflare，点餐网址 `https://order.smst.app`（`launch-plan.md` 2.8）。这一节全部【待服务器】，其中 Cloudflare 控制台的菜单名可能已经改了，以控制台为准。

### 5.1 建 Tunnel，装 cloudflared

1. Cloudflare 控制台 → Zero Trust → Networks → Tunnels → 新建（类型 Cloudflared），名字 `ury-shop`。
2. 控制台给出一条安装命令（Debian / Ubuntu，64 位），在服务器上执行；它把 cloudflared 装成系统服务。**这条命令里有 Tunnel 的令牌：不要贴到任何地方**，执行后 `history -d`。
3. 确认：`systemctl is-enabled cloudflared && systemctl is-active cloudflared`（开机自启、在运行）；控制台里 Tunnel 显示 Healthy。

cloudflared 装在系统上而不是 Docker 里：它连 `127.0.0.1:80`，这个端口只对本机和店内网络开放。

### 5.2 公共主机名

Tunnel → Public Hostname → 添加：

| 项 | 值 |
|---|---|
| Subdomain / Domain | `order` / `smst.app` |
| Service | `HTTP` → `localhost:80`；**公开入口部署并确认之后改成 `localhost:8082`**（4.2） |

控制台会自动建 `order` 的 DNS 记录。**不需要设"HTTP 主机头"**：我们的 nginx 不看 Host，80 端口永远是在用的站点。**切换站点（12/19）在服务器上做**（改 `.env` 的两行），不用动 Cloudflare。（这比 `launch-plan.md` 2.8 原来写的"在 Tunnel 里改主机头"简单，那里已更正。）

**只建这一个主机名。** 不给 POS、Desk、厨房屏幕建公网入口。

### 5.3 规则（Cloudflare 控制台，域名 `smst.app`）

**① 路径白名单**（Security → WAF → Custom rules → 新建，动作 **Block**），表达式：

    (http.host eq "order.smst.app" and not (
        http.request.uri.path eq "/order"
        or starts_with(http.request.uri.path, "/order/")
        or starts_with(http.request.uri.path, "/assets/")
        or starts_with(http.request.uri.path, "/files/")
        or starts_with(http.request.uri.path, "/api/method/ury.ury.api.self_ordering.")
    ))

- 依据【已读代码】：顾客页面（`self-order/src`）只调用 `ury.ury.api.self_ordering.*` 一个模块；页面是 `/order`；构建文件在 `/assets/ury/order/`；商品图片是 `/files/…`。顾客页面不用 Socket.IO，所以不放 `/socket.io`。
- **验证**：用手机流量把顾客流程走一遍（扫码、看菜单、图片、加购物车、下单、看订单），浏览器里没有被拦的请求；再试 `https://order.smst.app/pos`、`/app`、`/login`、`/api/method/login`、`/api/resource/User` 都是被拦截的页面。漏了就补，多了就删。

**② 限流**（Security → WAF → Rate limiting rules）：

    (http.host eq "order.smst.app" and starts_with(http.request.uri.path, "/api/method/ury.ury.api.self_ordering."))

同一个 IP 每 10 秒超过 **50 次** → Block 10 秒【估计，试营业时按 `health.sh` 的记录调；免费计划只有一条规则、10 秒窗口，以控制台为准】。注意：同一桌的几位顾客用店里的访客 Wi-Fi 时是**同一个 IP**，所以数字不能太小。

**③ 缓存**（Caching → Cache Rules）：`starts_with(http.request.uri.path, "/order") or starts_with(http.request.uri.path, "/api/")` → **Bypass cache**。不开 Cache Everything。（源站已经写了 `no-store`，这是第二道保险。设计 9.2.1。）

### 5.4 真实 IP

`.env` 里已经设好：`UPSTREAM_REAL_IP_HEADER=CF-Connecting-IP`，只信任从 Docker 网关来的请求（也就是本机的 cloudflared）。店内设备直接连 nginx，不带这个头，看到的是它们自己的 IP。

**验证**：用手机流量访问一次，`dc logs --tail 5 frontend` 里那一行开头应是手机的公网 IP，不是 `172.x`。如果是 `172.x`：把 `UPSTREAM_REAL_IP_ADDRESS` 改成日志里看到的那个地址所在的网段。

### 5.5 整体验证（`launch-plan.md` 2.8 第 5 步）

用手机流量（不连店内 Wi-Fi）：① 扫一张二维码，打开的是 `https://<公開ホスト名>/order/?t=…`，无证书警告；② 页面是点餐页或「未開放」；③ 5.3 的拦截生效；④ `curl -I` 看 `Cache-Control: no-store`，`CF-Cache-Status` 不是 `HIT`；⑤ 浏览器开发者工具里 `sid` 这个 Cookie 有 `Secure` 标记（只看这一列，**不要复制 Cookie 的值**）；⑥ `deploy_check` 的 `self ordering profile` 没有 FAIL。

**⑤ 没有 `Secure` 时看哪里（2026-11-29 订正：以前只写了去查 Tunnel 的设置，不完整）。** Frappe 只在它认为请求是 https 时给 Cookie 加 `Secure`（`frappe/auth.py` 的 `set_cookie`）。要三段都对：

| 段 | 要满足 | 状态 |
|---|---|---|
| cloudflared → nginx | 请求带 `X-Forwarded-Proto: https` | 【待服务器】 |
| nginx → 后台 | 原样传过去（第 4 节） | 【已读代码】 |
| 后台的 gunicorn | 信任来自 nginx 容器的这个头：`compose.ury.yaml` 里 `backend` 的 `FORWARDED_ALLOW_IPS: "*"`。默认只信任本机地址，而 nginx 是另一个容器；正式环境的 Frappe 也不用 `ProxyFix`（只有 `bench serve --proxy` 用） | 【已读代码】；开发容器里用临时 gunicorn 复现过：不设时带着 `https` 头也没有 `Secure`，设了才有；`http` 或不带头时都没有。【待服务器】 |

- 2026-11-29 在演练服务器上经 Tunnel 看到 `sid` 没有 `Secure`，当时还没有这个设置。**加了设置以后还没有在服务器上验证。**
- `"*"` 的意思是能直接连到 `backend:8000` 的来源都被信任。**`backend` 的端口不能对外发布**（`deploy/test.sh` 会检查 `compose.ury.yaml`）。
- **和 `"*"` 一起必须有 `GUNICORN_CMD_ARGS: "--forwarder-headers="`。** 受信任的来源还能发 `SCRIPT_NAME` 这类带下划线的头（gunicorn 的 `forwarder_headers`，默认 `SCRIPT_NAME,PATH_INFO`），`SCRIPT_NAME` 会把路径前面一段去掉。开发容器实测（直接发给临时 gunicorn）：只有 `"*"` 时，请求 `/order/api/method/ping` 带 `SCRIPT_NAME: /order`，**执行了 `ping`**，只允许 `/order` 的路径规则会被绕过；加上这个设置后没有执行。`PATH_INFO` 头在实测里没有改变结果。nginx 默认丢弃带下划线的请求头（模板和镜像文件里没有改这个默认值；【待服务器】），所以这是第二层。
  - `GUNICORN_CMD_ARGS` 是 gunicorn 自己读的环境变量，整个字符串是一个值。镜像的 `start.sh` 命令行里的选项优先于它，其中没有 `--forwarder-headers`。**以后要加别的 gunicorn 选项，写进同一行**，不要在别处再定义一次（会整个覆盖）。
  - `GUNICORN_WORKERS` / `GUNICORN_THREADS` / `GUNICORN_TIMEOUT` 是另一回事：`start.sh` 读它们，转成命令行选项。
  - 在服务器上验证（只输出 `pong` 的次数，应依次为 `1`、`0`；经 nginx，在服务器本机运行）：

        curl -s http://127.0.0.1/api/method/ping | grep -c pong
        curl -s -H 'SCRIPT_NAME: /order' http://127.0.0.1/order/api/method/ping | grep -c pong

- 店内的 http 网址：nginx 传的是 `http`，Cookie 不带 `Secure`，登录照常（按代码和复现；【待服务器】）。
- 在服务器上只看个数、不显示 Cookie（第一个数是 `sid` 的条数，第二个是其中带 `Secure` 的；应为 `1 1`，去掉 `-H` 那一段应为 `1 0`）：

      curl -s -D - -o /dev/null -H 'X-Forwarded-Proto: https' http://127.0.0.1/api/method/ping | tr -d '\r' | awk 'tolower($0) ~ /^set-cookie: sid=/ {n++; if (tolower($0) ~ /; *secure/) s++} END {print n+0, s+0}'

---

## 6. 开机后的自检【待服务器】

重启一次服务器（`sudo reboot`），什么都不要手工做，等 3 分钟：

    dc ps                                                    # 全部 running
    systemctl is-active cloudflared docker
    dc exec backend bench --site <在用的站点> execute ury.ury.api.deploy_check.ensure_ok

**2026-11-23 在 `drill.localhost` 上做过一次软重启，通过，见 8.8；冷启动、断电和设备重连还没验证。**

平板和收银台不用人管就能重新连上。再拔一次电源（有电池：不受影响；没有电池：来电后是否自己开机，见 1.2）。

---

## 7. B 部分的收尾：备份到 R2，再在另一个环境恢复（必须真的做一次）

演练不能只写文档：**备份能不能恢复，只有恢复过才知道**。第 3 节（建站点）完成后做下面四步，每步做完在表里填日期和结果。步骤的细节在 `operations.md` 第 2 节（R2 和备份密码在 2.2，手工跑一次在 2.3，还原在 2.4）。

| 步 | 在哪里做 | 做什么 | 验收 | 结果（日期） |
|---|---|---|---|---|
| 1 备份到 R2 | 服务器 | 先做 `operations.md` 2.2（R2 的桶、令牌、备份密码），再手工跑一次 `backup.sh`（2.3） | 本机 `/var/backups/ury/<站点>/` 和 R2 的桶里都有加密的 `.tar.enc`；`last-success` 有时间；没有错误邮件 | |
| 2 **在另一个环境恢复** | **开发电脑（不是服务器）** | 从 R2 下载那个文件，用**密码管理器里**的备份密码解密（不是服务器上那份），用 `bench new-site --source_sql` 恢复成一个新站点，`set-config encryption_key`，`migrate` | 能登录；菜单、桌子、账号都在；`deploy_check` 的 `encryption key` 和 `self ordering profile` 没有 FAIL（**已贴的二维码仍然有效**）。这一步同时证明密码管理器里的密码和服务器上的是同一个 | |
| 3 在服务器上建临时站点恢复 | 服务器 | `operations.md` 2.4 的办法：恢复到 `restore-test.smst.internal`，不动在用的站点；确认后 `bench drop-site`（**删之前先和店主确认**） | 2.4 的验收 ①②③ | |
| 4 整机重装演练 | 新的 NVMe 盘 | **最晚 12/8**：在新盘上按本文第 1～3 节重装，再从 R2 恢复到正式站点（`operations.md` 3.1 的"换盘步骤"） | 重装用的文档没有缺步骤；恢复后 `deploy_check` 全过；记下用了多长时间 | |

- **第 2 步要在另一台机器上做**：服务器上恢复成功，只能说明服务器上的文件和密码对得上；另一台机器能打开，才说明 R2 里的东西和密码管理器里的密码是独立可用的（服务器坏了、被偷了也能用）。
- 第 4 步是换盘与否的决策依据之一（`operations.md` 3.1）；换不换盘由店主在 12/8 前决定。

## 8. 演练记录（B 部分，2026-11-21）

对着真实的服务器（Ubuntu Server 24.04.5，在家里的网络上）做的，第 1 批全是只读检查，第 2 批改了一处配置并重启。**这里不写真实的 IP 和密码**（公开仓库，第 0 节）；地址写成 `<服务器地址>`。

### 8.1 第 1 批（只读检查）的结论

| 项 | 结果 | 之后要做的 |
|---|---|---|
| 系统和时区 | Ubuntu 24.04.5；时区 `Asia/Tokyo`，时钟已同步 | 无 |
| 磁盘 | NVMe 231 GB，已用约 6% | 无 |
| 交换区 | 已有约 8 GB，`swappiness` 默认值 | 只改 `vm.swappiness=10`，不再另建交换区（1.3） |
| 工具 | `smartctl`、`rclone`、`msmtp`、`ufw`、`curl` 已装；Docker 和 Docker Compose 已装 | 无 |
| 防火墙 | ufw 已启用，默认拒绝入站，只放行 22/tcp，来源是店内网段 | **不再加规则**：设备只访问 80/tcp（nginx，含 `/socket.io`）和 8081/tcp（演练站点），都是 Docker 发布的端口，**不经过 ufw**，靠 `compose.ury.yaml` 只绑定 `LAN_IP` 和 `127.0.0.1` 限制（1.4）。打印机是服务器连出去，出站默认允许 |
| SSH | 默认配置：`sshd_config` 里没有 `Port`、`PasswordAuthentication`、`PermitRootLogin`；**`ssh.socket` 按需启动**（Ubuntu 24.04 默认：`ssh.socket` 监听 22，有人连才拉起 `ssh.service`） | 关闭密码登录**暂不做**，等密钥登录测通后再决定 |
| 合盖 | `logind.conf` 里没有 `HandleLidSwitch`，默认合盖会休眠 | 第 2 批已修复（见 8.2） |
| 待重启 | `/var/run/reboot-required` 存在 | 第 2 批已重启 |

**关于 `sshd -T` 报 `Missing privilege separation directory: /run/sshd`、`systemctl is-active ssh` 是 `inactive`：** 不是故障。24.04 的 `ssh.socket` 按需启动：没有 SSH 连接时 `ssh.service` 不运行，`/run/sshd` 是它启动时才建的。在服务器本机终端查 SSH 配置，要看 `systemctl is-active ssh.socket`（应为 `active`），或直接读 `/etc/ssh/sshd_config` 和 `/etc/ssh/sshd_config.d/`。**在 socket 模式下 `sshd_config` 里的 `Port` 不起作用**，端口由 `ssh.socket` 的 `ListenStream` 决定。

### 8.2 第 2 批（写了一处配置，重启一次）

1. 新建 `/etc/systemd/logind.conf.d/ury-lid.conf`：`[Login]` 加 `HandleLidSwitch=ignore`、`HandleLidSwitchExternalPower=ignore`、`HandleLidSwitchDocked=ignore`。
2. `sudo systemctl kill -s HUP systemd-logind`，重启前先验证：`systemd-analyze cat-config systemd/logind.conf | grep -i lid` 读到三行 `ignore`，`busctl get-property org.freedesktop.login1 /org/freedesktop/login1 org.freedesktop.login1.Manager HandleLidSwitch` 返回 `s "ignore"`。
3. `sudo reboot`。重启后：`uptime` 约 1 分钟；`/var/run/reboot-required` 已不存在；网卡地址**没有变**；`ssh.socket` 和 `docker` 都是 `active`；上面三行 `ignore` 和 `busctl` 的 `s "ignore"` 仍然正确。

### 8.3 服务器现在的状态（2026-11-21，第 2 批之后）

- 时区 `Asia/Tokyo`；11/21 做了 `apt upgrade`（45 个包，含 systemd、netplan、cloud-init、snapd、docker-buildx-plugin 等）并重启；内核 6.8.0-151（之前已由自动安全更新装好），没有待重启项，`ssh.socket` 和 `docker` 都是 `active`，没有失败的服务；`/boot` 用了 17%，`/` 用了 6%。
- 启动：**升级后第一次重启起每次都卡在 GRUB，BIOS 里关闭 TPM 2.0 Security 后解决**，见 8.5。
- ufw 启用：默认拒绝入站，只放行店内网段的 22/tcp。
- SSH：默认配置（密码登录仍然开着），`ssh.socket` 按需启动。**还没配密钥。**
- 合盖已显式设为 `ignore`（`ury-lid.conf`）。**还没有 `mask` 休眠 / 挂起的 target**（1.2 的第二行），**也没有设 `consoleblank`**。
- Docker 和工具已装，**业务容器还没有起**（2 节之后）。
- 网络：有线网卡用的是 DHCP 分配的地址（家里的 Mesh 路由器做不了预留）；**11/21 的 apt 升级重启后，地址最后一段从 .187 变成了 .186**（没有做过任何网络设置），所以到店不预留就一定会变，见 1.1、`operations.md` 和 `launch-plan.md` 第 17 项。

### 8.3.1 第 3a 批（只读检查，2026-11-21）：无需操作

| 项 | 结果 | 结论 |
|---|---|---|
| `unattended-upgrades` | 已安装，`enabled` / `active` | 已完成，不需要 `apt install` |
| `Automatic-Reboot` | `"false"`（默认） | 已完成：不自动重启，需要重启的更新闭店后手工重启 |
| `20auto-upgrades` | 两行都是 `"1"`（每天更新软件包列表、每天装自动更新） | 已完成 |
| 自动更新的来源（`Allowed-Origins`） | Ubuntu `noble`、`noble-security` 和 ESM 安全源，**不含 `noble-updates`，也不含 Docker 的软件源** | 符合"只装安全更新"；Docker 的版本不会被自动更新改动 |
| `vm.swappiness` | 已是 `10`，`/etc/sysctl.d/99-ury.conf` 在 11/19 就建好了 | 已完成，不需要再写 |
| 休眠 target | **不 `mask`**（合盖已显式 `ignore`，见 8.2） | 不做 |
| 正在运行的 apt | 没有 | — |

所以 3a **没有剩下的写操作**。

### 8.5 升级之后每次重启都卡在 GRUB（2026-11-21，已处理）

**一句话：** 11/21 做完 `apt upgrade` 并重启之后，每次重启（`sudo reboot`，或 `poweroff` 后冷启动）的**第一次启动**都卡在 GRUB；在 `grub>` 里停留一会儿再回到菜单，或者输 `reboot` 再起一次，第二次才能进系统。在 BIOS 里关闭 TPM 2.0 Security 之后，连续 20 次都一次进系统。**店里要求断电后重新通电能自己启动，所以这个问题不处理就不能开店。**

**机器：** Dell Inspiron 3593（笔记本），BIOS 1.30.0（2024-03-07），Ubuntu 24.04，GRUB 2.12，Secure Boot 开启，`/boot` 是单独的 ext4 分区（`/dev/nvme0n1p2`），根分区是普通 LVM（不加密）。

**现象：**

- 第一次启动：默认的 Ubuntu 项报 `error: you need to load the kernel first`；`Advanced options` 报 `error: command failed`；屏幕上先出十几行 `error: command failed.`，最后一行是 `error: you need to load the kernel first.`，然后 `Press any key to continue...`。
- 在 `grub>` 提示符下：`ls (hd0,gpt2)/` 能列出 139、149、151 三套内核的文件，`echo`、`lsmod` 正常；`set root=(hd0,gpt2)`、`linux ...`、`cat`、`true`、`rmmod tpm` 都报 `error: command failed.`。**`true` 失败而 `echo`、`ls`、`lsmod` 正常，我们解释不了。**
- **故障是暂时的**：在 `grub>` 停留一会儿，按 `Esc` 回到菜单，选默认的 Ubuntu，就能直接进系统（不需要 `reboot`）；在 `grub>` 里输 `reboot` 后第二次启动也正常。
- 内核文件没有坏（三套都齐全，同一个 151 第二次就能启动）；硬盘 SMART 通过，Critical Warning 0，Percentage Used 4%，Integrity Errors 没变（7）。

**已知缺陷：** Launchpad [#1883785](https://bugs.launchpad.net/bugs/1883785)（Dell Inspiron 3593 间歇性启动失败）：症状相同，那边怀疑 GRUB 的 TPM 模块，有人在 `grub>` 里 `rmmod tpm` 或在 `/etc/grub.d` 加脚本绕过。那份报告是 Ubuntu 20.04 / GRUB 2.04，我们是 24.04 / GRUB 2.12，版本不同，**没有找到"已修复"的确认**。

**我们验证过的：**

| 验证 | 结果 |
|---|---|
| 故障状态下在 `grub>` 里 `rmmod tpm` | **被拒绝**（`error: command failed.`）。所以"在 `grub.cfg` 开头自动加 `rmmod tpm`"的方案（`/etc/grub.d/00_a_notpm`）**作废，没有实施** |
| 故障状态下 `Esc` 回菜单，选 Ubuntu | 能进系统（故障是暂时的） |
| BIOS 里关闭 TPM 2.0 Security 之后的 20 次启动（软重启和冷启动混合，不碰键盘） | **20 次全部一次进入系统**，没有再卡在 GRUB |

**没有验证过的（不要写成结论）：**

- **根因。** "TPM（固件 TPM，Intel PTT）在开机后一小段时间还没准备好，GRUB 的 `tpm` 模块这时出错"只是**推断**。没有任何 TPM 相关的报错文字（全是笼统的 `command failed`）；`lsmod` 上半部分滚出屏幕，没看到 `tpm`，但不能确定它不存在；没有量过"多少秒后恢复"。关闭 TPM 之后好了，说明 TPM 这条线**很可能**相关，但不能证明机制。
- 为什么 11/19～11/21 13:44 之间的两次重启正常，而 apt 升级之后的第一次重启起每次都失败。**我们没有证据说是这次升级造成的**（内核 151 早已装好；缺陷报告说是间歇性）。
- **"关机过夜（至少 8 小时）后冷启动"没有测**，也没有测"真实断电再通电"。这两项在店里的新环境才能测，见 `launch-plan.md` 第 18 项。
- 关闭 TPM 之后，别的 BIOS 或系统更新会不会让问题再出现。

**处理方式：** BIOS（Dell）→ Security → 关闭 **TPM 2.0 Security**（只改这一项，**不要点 Clear**）。可逆。我们不用 TPM 做磁盘加密，也不做度量启动，所以没有功能损失。关闭之后实测：`/dev/tpm*` 不存在；内核日志有 `No TPM chip found, activating TPM-bypass!`；`mokutil --sb-state` 仍是 `SecureBoot enabled`（已核对，Secure Boot 不受影响）。

**硬盘读数（对基线）：** Integrity Errors 7（基线 7，没变）；Unsafe Shutdowns 基线 46，排查期间启动失败时，在 GRUB 里输 `reboot` 和长按电源键强行关机两种做法都用过，次数增加到 48（**两种各多少次不记得**；长按电源键会计数是**推断，没有核对这块硬盘的计数规则**），这几次是我们自己造成的，**不是换盘理由**，也不是停电（`operations.md` 3.1）。

**BIOS 设置记录（Dell Inspiron 3593，BIOS 1.30.0，2026-11-22）：** Wake on AC = **ON**；TPM 2.0 Security = **关闭**；Secure Boot = **开启**；USB Wake Support = **关闭**。BIOS 升级、恢复出厂设置、换硬件之后要重新检查这四项（`operations.md` 第 4 节）。Wake on AC 的实测：`sudo poweroff` 完全关机，拔掉电源线 10 秒再插回，**不碰电源键，机器自己开机并进入系统**（**初步测试：电池还在，只拔了电源线**；电池耗尽之后再来电要到店里带 UPS 测，`launch-plan.md` 第 18 项）。

**教训：**

1. **升级内核之后，不要急着断定是升级造成的。** 间歇性、和时间有关的问题要**多次复现**再下结论；这次最初以为是"这次 `apt upgrade` 把启动弄坏了"，后来发现缺陷报告早就存在。
2. **重启前先确认退路：** `df -h /boot` 空间够；`ls /boot` 看有几套内核；备份是好的；**准备好 Ubuntu Live USB**；记得 `grub>` 里怎么手工引导。
3. **升级后的重启要在服务器本机的键盘和屏幕前做，不要只靠 SSH**：卡在 GRUB 时 SSH 连不上。
4. **一次只改一件事**，不然不知道是哪一件起了作用（这次先只关 TPM，不同时升 BIOS 或改别的启动设置）。
5. 不要把"在 `grub>` 里输 `reboot` 再起一次"当成处理方法：它每次都会让 Unsafe Shutdowns 增加（并触发邮件）。启动失败时长按电源键强行关机再开，同样不要当成处理方法：它也会让次数增加（**推断，没有核对这块硬盘的计数规则**）。两种做法都用过，具体各多少次不记得。

### 8.6 第 3c 批：镜像和容器（2026-11-22，演练站点名 `drill.localhost` / `drill2.localhost`，标签 `deploy-drill-2026-11-21`）

| 步 | 结果 |
|---|---|
| 目录、取代码、`apps.json` | `/opt/ury`；`frappe_docker` 固定在 `fbf76ed`；本仓库在标签 `deploy-drill-2026-11-21`（`e0899d0`）；`apps.json` 的三个版本固定 |
| 构建（后台，2.4） | **约 13 分钟**（日本时间 10:35:33 到 10:48:52），`EXIT=0`；镜像 `ury:deploy-drill-2026-11-21`，磁盘约 5.5 GB；`bench version`：erpnext 15.124.2、frappe 15.125.0、hrms 15.64.7、ury 3.0.0-beta.1；四个前端画面的文件都在 |
| `.env`（2.5） | 权限 600；密码是 hex 48 位（在服务器上生成，没有出现在屏幕和聊天里） |
| 启动（2.6） | 起了 10 个服务，`configurator` 退出 0，`db` healthy；80 和 8081 **只绑定在局域网地址和 `127.0.0.1`**；刚启动时 `curl` 返回 502，约一分钟后返回 404（站点还没建，正常）；**内存合计不到 600 MiB**（没有站点、没有数据时；有数据和访问之后要重新测，`operations.md` 第 5 节） |
| 实时推送设置（2.7） | `common_site_config.json` 里 `webserver_host` 是 `backend`，`webserver_port` 是 8000 |

**踩到的两个小坑**（已写进 2.6）：`source ~/.bashrc` 和 `dc` 在同一行里，别名找不到；刚起来时 `curl` 返回 502，要等约一分钟。

### 8.7 第 3d 批：建站点、站点设置、第一次备份（2026-11-22，`drill.localhost`）

| 步 | 结果 |
|---|---|
| A 建站点 | 在 tmux 里运行，数据库 root 密码（`.env` 的 `DB_PASSWORD`）和 Administrator 密码都是交互输入；`list-apps` 是 frappe 15.125.0、erpnext 15.124.2、hrms 15.64.7、ury 3.0.0-beta.1；输出最后 10 行没有 `Traceback`，末尾有 `Scheduler is disabled` |
| B1 `allow_tests` | 设为 0，已读回 |
| B2 定时任务 | `enable-scheduler`，`scheduler status` 读回已启用 |
| B3 `allow_error_traceback` | **推迟到设置向导之后做**（见 D 步） |
| C 第一次备份 | 见 3.4：数据库约 1 MB、gzip 完整、893 张表；配置备份只有 4 项，**新站点没有 `encryption_key` 是正常的**；文件名时间在设时区之前不可信 |

**更正：** 2026-11-22 前写的"站点配置里有 `encryption_key`"，对新站点不成立，有了加密内容才有。

### 8.8 第 G 批：重启后自检（2026-11-23，`drill.localhost`；一次软重启）

**这是一次「软重启」（`sudo reboot`）的干净记录。它不能代替 8.5 里的 20 次验收（软重启和冷启动混合），也不能代替上线计划第 18 项的断电测试。**

**验证过的**（重启前后各读一次，对比一致）：

| 项 | 结果 |
|---|---|
| 重启过程 | `sudo reboot` 一次，GRUB 正常走菜单进入系统，**没有出现 `error: command failed`** |
| 服务 | 10 个服务全部自动起来（`restart: unless-stopped`），没有 `restarting`；`docker` 是 `enabled` 和 `active` |
| 站点 | `curl http://127.0.0.1/` 返回 200（重启前后相同） |
| 数据 | Branch 1、URY Table 10、`drill-` 账号 3，重启前后相同 |
| 定时任务 | `Scheduler is enabled` |
| 备份 | 4 次备份（8 个文件）都在；重启前额外做了一次 `20261123_050334`（含导入后的数据，文件名时间是日本时间：站点时区已是 `Asia/Tokyo`） |
| `deploy_check` | `0 failed, 6 warnings`，和导入后相同的 6 条（receipt printer、registration number、QZ key and certificate、encryption key，加上 `dishes not for self ordering` 和 `test leftovers`），都在预期内 |
| 服务器地址 | 重启后仍是原来的那个（最后一位 `.186`；真实地址不写进文档），DHCP 预留见上线计划第 17 项 |
| 内核日志 | `journalctl -b -p err` 只有 VMX / SGX 被 BIOS 禁用、触摸板驱动查询失败（elantech）：与服务器用途无关 |

**没有验证的：**

| 项 | 为什么 |
|---|---|
| **冷启动**（断电后自动开机）和冷启动后的 GRUB | 这次只做了软重启；8.5 的 20 次验收里冷启动有，但那是 `drill` 站点和容器还没装时的验收；上线计划第 18 项（用电池耗尽的真实断电测试，至少 3 次含一次过夜）在店里做 |
| 平板和收银台不用人管就能重新连上 | 现在没有设备，没试过；6.1 里的那一句"平板不用管"仍然是**推测** |
| `cloudflared` | 还没装（第 5 节），重启后没有检查它 |
| 连续多次重启的稳定性 | 只重启了一次 |
| 重启后 `health.sh`、`stability_report.sh`、备份脚本是否自己按时跑 | 它们还没装（`/etc/ury/deploy.conf`、cron 都没建），放到 G-D 单独做。**G-D 装好后要核对：备份成功但日志里有 `NotImplemented` 的 ERROR 行时，`health.sh` 不会发「备份失败」或「备份过期」邮件**（读代码，它只看 `last-success` 的时间；不要改成查日志，见 `operations.md` 2.4 和 8.11） |
| 站点在断网或路由器重启后的表现 | 没试 |

### 8.9 H 步：浏览器逐项检查（2026-11-23，`drill.localhost`；H1～H6 做完，H7 没做）

**用户在浏览器里做的，我没有代做。** 账号是 `drill-manager`、`drill-cashier`、`drill-hall`（演练数据，不是真实店员）。

**通过的：**

| 项 | 结果 |
|---|---|
| 登录和开班 | 通过 |
| 服务员（`drill-hall`） | 没有底部栏、没有「伝票」，登录后直接进点餐界面（和代码一致：只点单的人走独立界面） |
| 送单 → 厨房 | 服务员送单后，厨房屏幕约 3 秒自己出现新单（**实时推送通过**）；按「提供」后单子从屏幕消失 |
| 店长（`drill-manager`） | 能开 `/mosaic/練習厨房`、能进 `/pos`（5 个按钮，含「ホール」）、能进 `/ury` |
| 收银员（`drill-cashier`） | 5 个按钮：ダッシュボード、レジ、テーブル、伝票、ホール；**没有「設定」**（代码里 `Footer.tsx` 永远隐藏，见上线计划第 29 项） |
| 付款 | 现金找零正确；现金＋刷卡混合支付通过；**只刷卡且金额超过合计时，界面拦截**，显示「お釣りは現金でのみお渡しできます」 |
| 钱箱 | 现金付款弹开，只刷卡不弹 |
| 小票 | 用 Epson TM-m30III-H 按「領収書を印刷」出纸；**日文正常**、支付方式正确；登録番号为空时印「未設定」 |
| 仪表盘 | 与手算一致：本日の売上 2,508、注文数 3、平均客単価 836、使用中桌子 1/10 |
| 改密码 | `drill-hall` 改密码后重新登录正常 |

**观察到的行为（不算问题，但要写下来，真店前要有人决定）：**

- **厨房屏幕按「提供」后，单子直接消失**，不是变成"已提供"。
- **付款成功后不自动出纸**，要按「［領収書を印刷］」。这是代码的设计（付款后只给几秒钟的提示按钮），没有开关（读代码确认，没有在演练站点上查）。
- **付款画面有「割引を適用」（百分比折扣）**，**店长页顶部有「引き出しを開ける」**。真店要决定谁能用。读代码的结果：折扣要 POS Profile 的「Enable Discount」打开，且角色在 URY Manager / URY Cashier / System Manager / Administrator 之内（后端），上限只有 100%，没有审批；前端的角色集合多一个 `URY Admin`，后端没有（只有 `URY Admin`、没有 System Manager 的账号会看到按钮但提交被拒）。
- **服务员登录后默认停在「Main Dining」页**（向导留下的桌子），不是「練習ホール」。
- **厨房卡片上 MD-03 后面的括号写「練習ホール」，但 POS 桌子列表里 MD-03 在「Main Dining」页下**。**没有核对原因。**
- **MD-03 上还有一张没付款的测试订单（注文 0002）**，收尾清理演练数据时要处理（先列清单，得到确认）。

**第一次测试时出现过「無効なリクエスト」**（400，响应是 `CSRFTokenError`）。**没有复现，原因未查清。** 我们认为是窗口和账号切换混用，页面会话失效，但**没有证实**；干净重测时没有出现。待办见上线计划第 30 项。

**没有验证的：**

- **服务端接口是否也拒绝"卡金额超过合计"的请求**：读代码的结论是会拒绝（`check_change_is_cash`，`make_invoice` 调用），**没有在演练站点上实际发过这样的请求**。
- **H7 收银关班**：没做。
- **长时间运行后会话过期的表现**（和上面的「無効なリクエスト」是同一个问题的一部分）。
- **真实菜名的小票版面**：演练只有「練習」开头的假菜名。
- 百分比折扣在报表里怎么体现：没查清。

### 8.10 F 步第一段：R2 配置和小文件读写测试（2026-11-23，`drill.localhost` 所在的服务器）

只做了 R2 的配置和读写测试。**没有跑 `backup.sh`，没有恢复演练**（那是第二段）。

**已验证的：**

| 项 | 结果 |
|---|---|
| 桶名 | 实际是 **`ury-backup`**（单数）。此前 `operations.md`、`ury-deploy.conf.example` 写的是 `ury-backups`，已统一改成 `ury-backup`（`deploy/test.sh` 用自己的 `r2:bucket`，不读示例文件，所以不受影响） |
| rclone | 服务器自带 **v1.60.1**，认 `provider = Cloudflare`；`rclone.conf` 里我们用的是 `region = auto`、`acl = private`、`no_check_bucket = true`，成功了；**没有逐项去掉验证过是否都必需**（配置内容见 `operations.md` 2.2） |
| 令牌 | 账户 API 令牌，权限 Object Read & Write，只对这个桶；**上传、列出、下载（内容比对一致）、删除（`deletefile`）都成功**，说明这个权限包含删除 |
| 账户 ID | 是 R2 概览页「Account Details」里的 **32 位十六进制串，不是邮箱**。用邮箱拼 endpoint 会得到 curl 的 SSL 握手失败 |
| 网络 | `curl https://<账户ID>.r2.cloudflarestorage.com` 返回 **400**，说明通 |
| `/tmp` 里的文件 | `sudo rclone` 下载到 `/tmp` 的文件属于 root，`/tmp` 有 sticky 位，普通用户 `rm` 被拒（Operation not permitted），要 `sudo rm` |
| 测试用的命令 | 列出用 `sudo rclone ls r2:ury-backup`（验证过） |

**没有验证、按推断写的：**

- **`rclone lsd r2:` 不适用于只对单个桶有权限的令牌**：这是按令牌权限推断的，**这次没有运行过 `lsd`**。文档里已改成用 `rclone ls r2:ury-backup`。

**观察到、原因不明：**

- 第一次上传（`rclone copyto`，v1.60.1）**第 1 次尝试报 `NotImplemented`（HTTP 501），第 2 次重试成功**；之后的下载和删除没有再出现。**原因没有查。** 猜测是老版本 rclone 第一次用了 R2 不支持的请求，**这只是猜测**。**待观察：F 做完后看是否需要升级 rclone。**

**没有做的（F 第二段）：** `backup.sh` 在这台服务器上的实际运行、口令文件 `/etc/ury/backup-passphrase` 和 `/etc/ury/deploy.conf`、从 R2 下载后在临时站点上恢复、R2 桶的 90 天规则。

**第二段的一处更正（命令表里的"清理容器里的临时文件"）：** `docker cp` 放进容器的文件属于 root，容器里的默认用户删不掉，要写成

    dc exec -u root backend rm /tmp/<文件名>

**这条是按 sticky 位推断的，没有验证。**

### 8.11 F 步第二段：R2 备份与恢复演练（2026-11-24，`drill.localhost`；临时站点 `restore-test.localhost`）

**实测的：**

| 项 | 结果 |
|---|---|
| 备份 | `sudo /opt/ury/app/deploy/backup.sh`：退出码 0，约 3 秒，生成 `/var/backups/ury/drill.localhost/20261124_145241-drill_localhost.tar.enc`，1228832 字节 |
| 上传 R2 | **第 1 次尝试返回 `NotImplemented`（HTTP 501），rclone 自动重试，第 2 次成功。** 两次运行（加上 8.10 的手动上传测试）都是这样 |
| R2 上的文件 | `sha256` 与本地相同；用 `/etc/ury/backup-passphrase` 解密成功，里面是 `…-database.sql.gz` 和 `…-site_config_backup.json` 两个文件 |
| 恢复到临时站点 | `restore-test.localhost`：`list-apps` 有 frappe、erpnext、hrms、ury；`migrate` 没有报错；Branch 1、URY Table 10、`drill-` 开头的用户 3，与备份前一致 |
| `deploy_check`（drill 对比恢复站点） | **只有两处差异：** 恢复站点多一条 FAIL「scheduler and jobs」，多一条 WARN「backups: no backup file in the last 24 hours」（这个站点自己没有备份，正常）。其余检查项（含 `self ordering profile`、`realtime configuration`）一致 |
| `drop-site` | 会**先自动备份，并把站点移到容器里的 `/home/frappe/frappe-bench/archived/sites/`**，里面有明文的数据库导出；已用 `dc exec -u root backend rm -r …` 删掉 |
| 目录权限 | `/var/backups/ury/<站点>/` 是 root 的 700，看目录要 `sudo ls` |
| 数据库 root 密码 | 新建站点和恢复站点都要输入，**就是 `/opt/ury/frappe_docker/.env` 里 `DB_PASSWORD=` 后面的值**（48 位十六进制，`2.5` 节生成）。提示符处粘贴，**不带 `DB_PASSWORD=` 前缀**，容易复制错 |

**推测、未验证：**

- **501 的原因**：推测是服务器上的 rclone 1.60.1 较旧，**这只是推测，没有验证**。F 做完后看是否需要升级 rclone（见 8.10）。
- **恢复后的调度器**：恢复站点多出的 FAIL「scheduler and jobs」，原因是 `new-site` 和 `restore` 之后调度器是关的；**推断 `restore` 不会自动重新打开，要手动 `bench --site <站点> enable-scheduler`，这一点没有验证**（临时站点没有去开它）。
- 备份文件名里的时间（`20261124_145241`）是站点时区的时间，站点时区已是 `Asia/Tokyo`（8.8），我没有再单独核对这一次。

**没有证明的：**

- **`encryption_key` 能不能随备份带回**：drill 站点还没有这个密钥（`deploy_check` 的 `encryption key` 仍是 WARN），所以这次恢复**没有演练到这一环**。
- **在另一台机器（开发电脑）上把数据库真的恢复成站点**：没有做（见下面「开发电脑上的下载和解密」，只做到下载、解密、校验导出文件）。
- `backup.sh` 由 cron 自动按时跑、备份失败时的邮件：还没装（G-D）。

**对运维的几点（详细写在 `operations.md` 2.4）：** 密码都在提示符处输入；恢复后要核对调度器；归档目录里有明文数据库导出，要删；**不能用日志里有没有 ERROR 来判断备份失败**（501 重试会产生 ERROR 行，但退出码是 0），要看退出码和 `last-success`。

**开发电脑上的下载和解密（2026-11-24，实测；用密码管理器里的备份口令，不用服务器上的那份）**

在开发电脑的 WSL 终端里做的。**下面的命令是按这次的做法整理的写法，不是逐字复制的终端记录。**

| 项 | 结果 |
|---|---|
| 工具 | 开发电脑上没有 rclone，从 rclone 官网下载官方二进制（**v1.76.0**）到一个临时目录，不用 `sudo`；**没有校验签名**；没有 `unzip`，用 `python3` 的 `zipfile` 解压 |
| R2 访问 | **没有写 rclone 配置文件**，用环境变量 `RCLONE_CONFIG_R2_*`；密钥用 `read -s` 输入，不回显 |
| 列出 | `rclone lsl` 列出 R2 上的备份文件，**1228832 字节**，与服务器上的一致 |
| 下载 | `rclone copy` 下载后，`sha256` 与服务器本地的相同。**下载没有出现 501**（501 只在服务器上传时出现）；**这不能说明新版 rclone 修好了上传，上传的 501 原因仍未知** |
| 解密 | 用**密码管理器里的**备份口令解密成功。口令 40 位，服务器上的口令文件 41 字节，**推断多出的 1 字节是末尾换行**（`-pass file:` 只读第一行；在别处用环境变量或手输时，不能带换行） |
| 解出的文件 | 数据库导出 1222545 字节，配置 113 字节，与服务器上的**完全一致**；`gunzip -t` 通过；里面有 893 张 `CREATE TABLE`；开头是 Frappe 的元数据头（frappe 15.125.0） |
| 清理 | `unset` 了环境变量，`rm -r` 了临时目录，`env` 里没有残留的 `RCLONE_CONFIG` |

**第一次输入 Secret Key 失败的经过：** 多带了 1 个字符（65 位，正常是 64 位），R2 返回 `SignatureDoesNotMatch`；用密码管理器的「复制」按钮重新复制后成功。**粘贴密钥后先看长度，不对就重新复制**（Access Key 32 位、Secret Key 64 位，**这是我们对 R2 令牌的印象，没有逐项核对官方说明**）：

    echo "${#RCLONE_CONFIG_R2_SECRET_ACCESS_KEY}"      # 预期 64；不是就重新复制，不要往下做

**`read -s` 会把粘贴的下一行当成输入，所以要把"read 那一行"和"后面的命令"分开，各粘贴一次**（写在一起，下一行的命令会被当成密钥读进去）：

第一步，只粘贴这一行，然后在提示处粘贴密钥（不回显），回车：

    read -s -p 'Secret Access Key: ' RCLONE_CONFIG_R2_SECRET_ACCESS_KEY; echo

第二步，等上一步结束后，再粘贴下面这些（`<…>` 用密码管理器里的值；Access Key ID 同样用 `read -s` 先读进变量，此处略）：

    export RCLONE_CONFIG_R2_SECRET_ACCESS_KEY
    export RCLONE_CONFIG_R2_TYPE=s3 RCLONE_CONFIG_R2_PROVIDER=Cloudflare RCLONE_CONFIG_R2_REGION=auto RCLONE_CONFIG_R2_ACL=private RCLONE_CONFIG_R2_NO_CHECK_BUCKET=true
    export RCLONE_CONFIG_R2_ENDPOINT=https://<账户ID>.r2.cloudflarestorage.com
    <临时目录>/rclone lsl r2:ury-backup/<站点>/
    <临时目录>/rclone copy r2:ury-backup/<站点>/<文件> <本机目录>/

收尾：`unset` 所有 `RCLONE_CONFIG_R2_*`，删掉临时目录，`env | grep RCLONE_CONFIG` 应当没有输出。

**没有证明的（这一段）：**

- **在开发电脑上把数据库真的恢复成站点**：没做，只做到下载、解密、校验导出文件。原因：开发电脑上有开发用的 bench，不想冒险。所以"另一台机器上恢复出能用的站点"这一环，**只证明了文件能取回、能解开、内容完整，没有证明能恢复**。
- `encryption_key` 能否随备份带回（drill 上还没有）。
- cron 自动备份和失败邮件（G-D）。

### 8.12 I 步：关闭 SSH 密码登录（2026-11-24，演练服务器）

**实测的：**

| 项 | 结果 |
|---|---|
| 关之前的有效设置 | `passwordauthentication yes`、`pubkeyauthentication yes`、`kbdinteractiveauthentication no`、`permitrootlogin without-password`；`/etc/ssh/sshd_config.d/` 里只有 `50-cloud-init.conf`（内容是 `PasswordAuthentication yes`，27 字节）；`authorized_keys` 99 字节 |
| 做法 | 新建 `/etc/ssh/sshd_config.d/00-ury-hardening.conf`，内容一行 `PasswordAuthentication no`，权限 600、属 root。**没有改 `50-cloud-init.conf`**（避免 cloud-init 重写它）。`sshd` 对重复的设置是**先读到的生效**，`00-` 排在 `50-` 前面；`sshd -T` 显示 `passwordauthentication no`，证明了这一点 |
| 顺序 | ① 先在**第二个终端**验证密钥登录；② `sudo sshd -t` 检查语法；③ `sudo systemctl reload ssh`（**不会断开现有的会话**）；④ 在第二个终端验证两条：密钥登录输出 `KEY_LOGIN_OK`；密码登录**直接**返回 `Permission denied (publickey)`，不再问密码。**服务器这边的窗口全程不关**，用来回滚 |
| 回滚 | `sudo rm /etc/ssh/sshd_config.d/00-ury-hardening.conf && sudo systemctl reload ssh` |

**必须记住：**

- **关了之后，只有那一把密钥能进服务器。** 管理者的电脑上那把 `ury_server` 密钥**有口令**（`ssh` 会问 `Enter passphrase for key`），口令存在密码管理器里。**密钥文件和口令都要备份**（备份到不同的地方），密钥**只放在管理者的电脑上**，不放服务器、不放仓库、不发给别人。丢了密钥或忘了口令，就进不了服务器的 SSH。

**没有证明的：**

- **在服务器现场用键盘和显示器直接登录是否可用**：没有回答。按 `sshd` 配置的作用范围，这个设置只管 SSH，本机登录走的是系统自己的登录，不受影响，**这是推断，没有试过**。如果密钥丢了，这是唯一的补救办法，所以上线前要在服务器旁试一次。
- **重启服务器后配置仍然生效**：还没重启过，没有验证（文件在 `sshd_config.d/` 里，按理重启后仍被读取，**这是推断**）。

### 8.13 G-D 步骤表（健康检查、定时任务、失败邮件、备份定时）【步骤表 2026-11-24 写；第 1～15 步 2026-11-25、第 16～18 步 2026-11-26 已在服务器上做过】

依据：`deploy/health.sh`、`backup.sh`、`lib.sh`、`ury-deploy.conf.example`、`operations.md` 第 1 节。**步骤表里的预期输出是写表时读代码得出的，不是实测；实测结果见表后的「实测记录（2026-11-25）」。** 时间是估计。**所有真实值（邮箱、SMTP 的账号和应用专用密码）只在服务器终端里输入，不进仓库、命令行参数、聊天。** 标记：**【联网】** 要访问外网；**【真实值】** 要你提供真实邮箱或密码。`/etc/ury/deploy.conf` 和 `/etc/ury/backup-passphrase` 在 F 步已建过。

前提：8.10、8.11 做完（R2 能传、`backup.sh` 跑通过一次）。

| 步 | 命令（在服务器 tmux 窗口里） | 写/只读 | 预期输出 | 时间 | 停止条件 |
|---|---|---|---|---|---|
| 1 | `which msmtp; systemctl is-active cron; timedatectl \| grep "Time zone"; sudo ls -l /etc/ury/ /var/log/ury/ /var/backups/ury/` | 只读 | `msmtp` 有路径；`active`；`Time zone: Asia/Tokyo`；三个目录都在 | 1 分钟 | `msmtp` 找不到（先 `sudo apt install -y msmtp msmtp-mta`，**【联网】**，写）；时区不是 `Asia/Tokyo`（cron 的时刻按系统时区，**先停，别装 cron**） |
| 2 | `sudo grep -E '^(SITES\|ACTIVE_SITE\|COMPOSE_DIR\|RCLONE_REMOTE\|SSD_DEVICE)=' /etc/ury/deploy.conf` | 只读 | `SITES` 和 `ACTIVE_SITE` 是演练站点，`RCLONE_REMOTE` 是 `r2:ury-backup`，`COMPOSE_DIR` 与 `.env` 所在目录一致 | 1 分钟 | 任何一项不对：先改对再往下 |
| 3 | `sudo nano /etc/ury/deploy.conf`：把 `MAIL_TO`、`MAIL_FROM` 换成真实邮箱，`SERVER_NAME` 换成一个好认的名字（邮件主题里会出现） | 写 | 无输出 | 3 分钟 | **【真实值】** 在**服务器的 tmux 窗口里**用 nano 输入，邮箱不要贴到聊天。`MAIL_TO` 若仍是 `…@example.com`，`health.sh` 里「意外断电」邮件不会发（读代码：`mail_configured`），**其余提醒照常发** |
| 4 | `sudo bash -c '. /etc/ury/deploy.conf; case "$MAIL_TO" in ""\|*@example.com) echo NOT_SET;; *) echo SET;; esac'` | 只读 | `SET`（不显示邮箱） | 几秒 | `NOT_SET`：回到第 3 步 |
| 5 | `sudo install -m 600 /dev/null /etc/msmtprc && sudo nano /etc/msmtprc`：按 `operations.md` 1.1 的模板粘贴（SMTP 主机、端口 587、发信邮箱、应用专用密码）；存盘后 `clear; tmux clear-history` | 写（新文件） | 无输出 | 5 分钟 | **【真实值】【联网】** SMTP 账号和应用专用密码**只在服务器的 tmux 窗口里用 nano 输入**（Gmail 和其他 SMTP 的两种占位符写法见 `operations.md` 1.1）；建议专门开一个邮箱给服务器用，不用主邮箱 |
| 6 | `sudo stat -c '%a %U' /etc/msmtprc; timeout 5 bash -c '</dev/tcp/<SMTP主机>/<端口>' && echo REACHABLE`（`<端口>` 要和 `/etc/msmtprc` 里的 `port` 一致：**Gmail 和「587 / STARTTLS」的写法查 587；「465 / SSL/TLS」的写法查 465**） | 只读 | `600 root`；`REACHABLE` | 几秒 | **【联网】** 不是 `REACHABLE`：网络或路由器拦了这个端口（587 或 465），停下来 |
| 7 | `sudo bash -c '. /etc/ury/deploy.conf; printf "Subject: test\n\nhello\n" \| msmtp "$MAIL_TO"'` | 写（发一封邮件） | 无输出，几十秒内收到邮件（看垃圾邮件夹） | 2 分钟 | **【联网】** msmtp 报认证失败 / TLS 错误：停下来，**不要把报错里的账号信息贴到聊天**，只说是哪一类错误 |
| 8 | `sudo /opt/ury/app/deploy/health.sh record; echo exit=$?; sudo tail -15 /var/log/ury/health-$(date +%F).log` | 写（日志文件；**如果有指标越线会发邮件**） | `exit=0`；日志里有这一小时的块（内存、交换区、负载、磁盘、每个容器的内存） | 约 1 分钟 | `exit` 不是 0、有 `Traceback` 或 `cannot read`：停下来。**注意**：`record` 只在有指标越线时发邮件（备份超过 26 小时、磁盘超过 80%、内存或交换区连续 2 次越线、有服务没在运行、SSD 寿命或自检异常、SSD 读数比基线差、意外断电次数增加、服务器地址变了、**Tunnel 不在线**）；**备份没超期时，只要其余项没越线，就不发邮件**。**第一次跑 `record` 可能同时收到两封：「服务器发生过意外断电」**（意外断电次数比基线大，且 `MAIL_TO` 不是示例地址）**和「Tunnel 不在线」**（还没建 Tunnel；`/etc/ury/deploy.conf` 里写了 `CHECK_TUNNEL=0` 且服务器上的 `health.sh` 是带这个开关的版本时才不发，见 `operations.md` 第 3 节）。读代码得出。同一类提醒 6 小时内只发一次。日志文件是 `$LOG_DIR/health-<日期>.log`，`LOG_DIR` 来自 `deploy.conf`，示例值是 `/var/log/ury`（脚本里没有默认值；日期按日本时间） |
| 9 | `sudo /opt/ury/app/deploy/health.sh daily; echo exit=$?` | 写（发一封日报） | `exit=0`；收到「每日报告」，里面有内存、交换区、磁盘、备份年龄、SSD、服务器地址一行、`deploy_check` 的 `failed` 行 | 约 1～2 分钟（要跑一次 `deploy_check`） | 5 分钟内没收到：看命令输出里有没有 `the mail could not be sent`，有就回到第 5～7 步 |

第 10～15 步命令里有管道符，**放在下面的代码块里，不放在表格里**（表格里要转义，照抄会出错）。第 16 步起回到表格。

#### 第 10 步：备份失败邮件的测试（不做备份；分 10a～10d，按顺序做）

**临时配置只有两行，里面没有邮箱和任何真实值**：第一行读入真实配置（邮箱仍然从 `/etc/ury/deploy.conf` 的 `MAIL_TO` 来），第二行只把口令文件改成一个不存在的路径。

**`backup.sh` 怎么读到它（读代码）：** 靠环境变量 `URY_DEPLOY_CONF`。`backup.sh` 里没有直接写这个名字：`backup.sh` 第 8 行载入 `lib.sh`；`lib.sh` 第 5 行在变量没设时默认用 `/etc/ury/deploy.conf`，第 6～9 行文件读不到就退出（退出码 2），第 11 行读入这个文件。之后 `backup.sh` 第 13 行发现口令文件不存在，发「备份失败」邮件，退出码 1；它之前只有第 12 行确保 `BACKUP_DIR` 目录存在。

**变量没生效时会怎样（读代码）：** `backup.sh` 读真实配置，对 `SITES` 里的每个站点做一次**完整的真备份**。**不只是多一份备份**，它和每天 03:30 的正常备份一样，还会清理旧文件：第 22 行在容器里生成一套未加密的备份；第 53 行上传 R2；第 34 行**删除**本机超过 `KEEP_LOCAL_DAYS` 天的加密包；第 35 行**删除** R2 上该站点目录里超过 `KEEP_REMOTE_DAYS` 天的文件；第 36 行**删除**容器里该站点备份目录中超过 3 天的**所有文件**（`find -mtime +3`）；第 68 行全部成功时更新 `last-success`。它不改站点的业务数据。**所以 10b 没通过就不要做 10c。** 注意：真备份失败时退出码也是 1、邮件标题也是「备份失败」，**只看 `exit=1` 不能证明测试正确**。

**10a**（写：一个临时文件；几秒）

    sudo install -m 600 /dev/null /tmp/ury-fail.conf && printf '%s\n' '. /etc/ury/deploy.conf' 'BACKUP_PASSPHRASE_FILE=/nonexistent' | sudo tee /tmp/ury-fail.conf >/dev/null

- 预期：没有输出。
- 停止条件：任何报错。

**10b**（只读；1 分钟）

    sudo cat /tmp/ury-fail.conf
    sudo env URY_DEPLOY_CONF=/tmp/ury-fail.conf bash -c '. /opt/ury/app/deploy/lib.sh; echo "$BACKUP_PASSPHRASE_FILE"'
    test ! -e /nonexistent && echo OK
    sudo cat /var/backups/ury/last-success

- 预期：依次是上面说的那两行；**只有** `/nonexistent`；`OK`；一个日期时间（记下来，10d 要对照）。
- 停止条件：任何一项不符，**不要做 10c**。

**10c**（写：发一封邮件；联网；约 1 分钟，正常几秒结束）

    sudo env URY_DEPLOY_CONF=/tmp/ury-fail.conf /opt/ury/app/deploy/backup.sh; echo exit=$?

- 预期：终端一行 `<日本时间> MAIL: [<SERVER_NAME>] 备份失败`，然后 `exit=1`；收到邮件，正文是「找不到加密密码文件 /nonexistent，没有做备份。」。
- 停止条件：`exit` 不是 1；出现 `the mail could not be sent`；输出里有 `backup of …`（说明做了真备份）；邮件正文不是上面那一句；5 分钟没收到邮件。命令迟迟不结束可能是在做真备份，**不要中断**，等它结束再报告。

**10d**（只读；几秒）

    sudo cat /var/backups/ury/last-success

- 预期：和 10b 记下的时间相同。
- 停止条件：时间变了（做了真备份）。

#### 第 11 步：删除临时文件（**删除，先问负责人确认**；几秒）

    sudo rm /tmp/ury-fail.conf
    sudo ls /tmp/ury-fail.conf

- 预期：`rm` 没有输出；`ls` 报 `No such file or directory`。
- 停止条件：没有得到确认就不删；`ls` 仍能看到文件。

#### 第 12 步：看 root 现在的 crontab（只读；几秒）

    sudo crontab -l

- 预期：`no crontab for root`。
- 停止条件：已经有别的任务，停下来，列给负责人看。

#### 第 13 步：装定时任务（写：root 的 crontab；约 3 分钟）

用的是 **root 的 crontab**。cron 按系统时区触发（第 1 步已确认是 `Asia/Tokyo`），`/var/log/ury` 必须已经存在（不存在时写 `cron.log` 的重定向失败，脚本不会运行）。

    sudo env EDITOR=nano crontab -e

在文件末尾粘贴下面这些（和 `operations.md` 1.2 相同），存盘退出：

    # cron 默认的 PATH 里没有 sbin，smartctl 装在 /usr/sbin
    PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
    # 每小时记录一次健康状况，超过阈值发邮件
    5 * * * *   /opt/ury/app/deploy/health.sh record >> /var/log/ury/cron.log 2>&1
    # 每天 03:30 备份（闭店后）
    30 3 * * *  /opt/ury/app/deploy/backup.sh >> /var/log/ury/cron.log 2>&1
    # 每天 08:00 一封日报（没事也发）
    0 8 * * *   /opt/ury/app/deploy/health.sh daily >> /var/log/ury/cron.log 2>&1

- 预期：存盘后显示 `crontab: installing new crontab`。**装好并跑过一次以后（第 15 步），日志里 `ssd:` 那一行要有数字**；没有数字（`?`）而手工运行时有，说明 cron 环境缺 `smartctl`。**加了 `PATH` 行后已实测能读到（2026-11-25）；不加会读不到仍是推断。**
- 停止条件：保存时报语法错误（`errors in crontab file`）。
- 装上后 `record` 每小时运行：还没建 Tunnel 时，「Tunnel 不在线」大约每 6～7 小时发一次，除非服务器上的脚本已更新到支持 `CHECK_TUNNEL` 的版本并写了 `CHECK_TUNNEL=0`（`operations.md` 第 3 节）。

#### 第 14 步：核对装好的内容（只读；几秒）

    sudo crontab -l | grep -v -e '^#' -e '^$'

- 预期：**正好 4 行**：1 行 `PATH=…`，3 行任务（时间是 `5 * * * *`、`30 3 * * *`、`0 8 * * *`），每个任务在一行里，和第 13 步一致。（注释行和空行被过滤掉了。）
- 停止条件：行数不是 4、某一行被断成两行、`PATH` 行缺 `/usr/sbin`、`/usr/bin`、`/sbin`、`/bin` 中任何一个，回到第 13 步。

#### 第 15 步：看 cron 跑出来的第一次记录（只读；最多等约 1 小时）

装好以后，**等下一个每小时的第 5 分钟过去**（例如 14:20 装好，等到 15:06 以后）。**不要在这之前手工运行 `health.sh record`**，否则分不清哪一段是 cron 写的。

    sudo ls -l /var/log/ury/
    sudo grep -E '^(== |ssd:)' /var/log/ury/health-$(date +%F).log | tail -4
    sudo tail -20 /var/log/ury/cron.log

- 预期：最后一个 `== ` 行的时间是刚过的第 5 分钟（日本时间）；它下面的 `ssd:` 行里 `used_percent`、`written`、`health` **都有值（寿命和写入量是数字，`health=PASSED`）**，后面还有 `spare=`、`media_errors=`、`unsafe_shutdowns=` 等数字。`cron.log` 存在，**可能是空的**（`record` 只在发邮件时往屏幕写字）；里面没有 `command not found`、`cannot read`、`Permission denied`。
- 怎么判断 `?`：和第 8 步手工运行的那一段对比。**手工有数字、cron 是 `?`** → cron 环境找不到 `smartctl`（查 `PATH` 行，`command -v smartctl` 看它装在哪里）；**两段都是 `?`** → 不是 cron 的问题，查 `SSD_DEVICE` 和 `smartctl` 本身。**这时硬盘告警不会触发，也没有任何提示。加了 `PATH` 行后已实测能读到（2026-11-25）；不加会读不到仍是推断。**
- 停止条件：过了第 10 分钟还没有新的一段（看 `systemctl status cron` 和 `sudo journalctl -u cron -n 20`）；`ssd:` 行有 `?`；`cron.log` 里有上面那几类报错。

| 步 | 命令（在服务器 tmux 窗口里） | 写/只读 | 预期输出 | 时间 | 停止条件 |
|---|---|---|---|---|---|
| 16 ✅ 已完成（2026-11-26） | **第二天** 03:30 之后：`sudo cat /var/backups/ury/last-success; sudo ls -l /var/backups/ury/<站点>/; sudo rclone ls r2:ury-backup/<站点>/` | 只读 | `last-success` 是当天 03:30 左右（日本时间）；本机和 R2 各多一个 `.tar.enc`，大小相同 | 1 分钟 | 没有新文件：看 `cron.log`；**注意 R2 上传会先出现一次 `NotImplemented`（501）再重试成功，日志里有 ERROR 行不算失败**，只看退出码和 `last-success`（`operations.md` 2.4） |
| 17 ✅ 已完成（2026-11-26） | **核对 501 不会误报**（8.4 里写的 G-D 待办）：确认 `cron.log` 里有 501 的 ERROR 行，但**没有**收到「备份失败」「备份过期」邮件 | 只读 | 日志有 ERROR 行，邮箱里没有备份失败邮件 | 5 分钟 | 收到了备份失败邮件：说明 `health.sh` 或 `backup.sh` 误判，停下来 |
| 18 ✅ 已完成（2026-11-26） | **第二天** 08:00：收到「每日报告」 | 只读 | 一封邮件，内容正常；这封是 cron 发的，**「SSD：」一行要有数字**（`?` 的判断见第 15 步） | — | 08:00 过了半小时没收到：这正是这封邮件的用意（"没收到 = 服务器或邮件坏了"），先查服务器是否在运行 |
| 19 | 可选：`sudo /opt/ury/app/deploy/stability_report.sh preliminary --from "<今天的日期> 00:00:00"` | 只读 | 数据不足时说「数据不足」，退出码 2 | 几秒 | 只是看脚本能跑；真正的稳定性测试从 12/14 开始 |

**运行中的记录（2026-11-25，店主在服务器上看到的）：** 写表时还没有在服务器上跑过，之后 `health.sh record` 已在服务器上运行过。服务器上的 `alerts/ssd-unsafe`（在 `LOG_DIR` 下）**记下的是 63**；看到这个数时基线 `SSD_BASELINE_UNSAFE` 还是 46（之后已改，见本段末尾）。**来源基本清楚（自己的操作：在 GRUB 里输入 `reboot` 或长按电源键），次数无法逐次核对（2026-11-25 店主补充）：** 店主做的 25 次热起/冷起实验里，冷起的做法是先 `sudo poweroff`（正常关机）再按电源键开机，**这类不增加意外断电次数（推断，没有在这块硬盘上核对）**。会增加次数的是**启动引导失败时的两种做法：按 `c` 进入 GRUB 命令行输入 `reboot`（8.5 的记录），或长按电源键强行关机**（长按电源键会计数是**推断，没有核对这块硬盘的计数规则**）。两种店主都做过，**各多少次不记得**。11/22 排查启动故障时涨了 2（46→48，见 8.5）。11/22 之后的实验里也有强行关机，具体用的哪种做法没有记录。8.5 原来只记了 GRUB `reboot`，2026-11-25 已补上长按电源键。从 48 到 63 多了 15 次，**增加的次数不能逐次对应**。同期 `media_errors` 7、`spare` 75%、自检 `PASSED`、`critical_warning` `0x00`，均无变化。**基线已改（2026-11-25）：** 店主把服务器 `/etc/ury/deploy.conf` 里的 `SSD_BASELINE_UNSAFE` 从 46 改成 **63**。依据：`smartctl` 当前读数仍是 63；`last -x` 里没有 `crash`；11/23 05:08 之后没有再重启；硬盘其他健康项无变化；增加的来源是自己的操作（在 GRUB 里输入 `reboot` 或长按电源键），次数无法逐次核对。`SSD_BASELINE_DATE` **没改**（仍是 2026-11-21），因为其他几项基线没变。`alerts/ssd-unsafe` 状态文件里是 63，与新基线一致，**没有删除**。 提醒的比较值是状态文件里的数，所以下一封仍是次数超过 63 时才发；基线影响的是邮件和日报里显示的「基线」数字。

**会联网的步骤：** 1（只在要装 `msmtp` 时）、5、6、7、9、10、16（R2）。**需要你提供真实值的步骤：** 3（邮箱）、5（SMTP 账号和应用专用密码）。

**没有验证的（写表时的状态，做之前就要知道；之后看到的见下面的「实测记录」）：** 以上预期输出都是读代码得出的；邮件到达时间、`msmtp` 对你选的邮箱服务的具体报错、cron 在这台机器上的行为、`health.sh` 里 SSD 检测（`smartctl`）在这台笔记本上的输出、`deploy_check` 在日报里的一行内容，都还没有在服务器上看过。

#### 实测记录（2026-11-25，演练服务器）

时刻都是日本时间。邮箱、SMTP 的主机名和账号等真实值不记在这里。

**第 1～9 步**

- `msmtp` 已装，时区 `Asia/Tokyo`，cron 在运行，三个目录都在。
- `MAIL_TO`、`MAIL_FROM` 已写入 `/etc/ury/deploy.conf`：邮箱用 `read` 输入，不写进命令行；注意 `read` 会在屏幕上回显，截图或复制输出前要遮住（配置邮箱时两个邮箱地址因此出现在了聊天里，没有进仓库）。
- `/etc/msmtprc`：SMTP 服务是公司域名邮箱的 SMTP 服务，端口 465（SSL/TLS，`tls_starttls off`）。
- 端口 465 可达，证书校验 OK：用 `openssl s_client` 检查过（检查的是 SMTP 主机的 TLS）。
- 第一次发测试邮件返回 535（认证失败）；原因没有查清，怀疑是密码不对（没有用其他邮件客户端核对）；换成新建的专用邮箱和新密码后通过。
- 第一次运行 `health.sh record` 收到两封邮件（「服务器发生过意外断电」「Tunnel 不在线」），两封都已查清。
- `health.sh daily` 收到了日报；`deploy_check` 是 0 failed、6 warnings。

**第 10、11 步**

- 用 `/tmp` 下只有两行的临时配置（`. /etc/ury/deploy.conf` 和 `BACKUP_PASSPHRASE_FILE=/nonexistent`）触发了「备份失败」：`exit=1`，邮件正文是「找不到加密密码文件 /nonexistent，没有做备份。」，`last-success` 没有变。
- `URY_DEPLOY_CONF` 变量在服务器上确认生效。
- 临时文件已删除。

**服务器上的脚本和配置**

- `/opt/ury/app` 已更新：先 `fetch`，再 `checkout --detach` 到 `3656139`。原来是 `1914b90`，回滚命令保留：`git -C /opt/ury/app checkout --detach 1914b90`。
- `CHECK_TUNNEL=0` 已写入 `/etc/ury/deploy.conf`，日报里出现了「Tunnel 检查：已关闭」。Tunnel 建好后要删掉这一行（`launch-plan.md` 第 33 项）。
- 基线 `SSD_BASELINE_UNSAFE` 已改成 63（依据见上面的「运行中的记录」）。

**第 12～15 步**

- root 原来没有 crontab。
- 用 `printf` 管道接 `crontab -` 一次装入 `PATH` 行和三个任务（命令带保护：已经有 crontab 就停）。这次用的是这个做法，没有照第 13 步用编辑器粘贴。
- `crontab -l` 核对（过滤掉注释行和空行），正好 4 行。
- crontab 文件的修改时间是 11:57；12:05 第一次 `record` 准时运行。日志里 `ssd:` 一行有数字；`cron.log` 是空的，没有报错。
- 结论：cron 里加了 `PATH` 之后，`smartctl` 能找到。（没有试过不加 `PATH` 的情况，所以「不加就找不到」仍是推断。）

**第 16 步（2026-11-26，03:30 自动备份）**

- cron 按时触发；`last-success` = 2026-11-26 03:30:06。
- 本机 `/var/backups/ury/drill.localhost/` 和 R2 各多一个 `20261126_033002-drill_localhost.tar.enc`，大小 1351712 字节，两边一致。加上之前两个共 3 份（1228832、1290272、1351712 字节）。
- `cron.log` 里依次是：501 `NotImplemented` → `Attempt 1/3 failed` → `Attempt 2/3 succeeded` → `backup of drill.localhost: …（1.3M）`。整个过程约 4 秒（03:30:02～03:30:06）。没有 `FAILED` 行。

**第 17 步（2026-11-26，501 不会误报）**

- 03:30 前后到 08:00 日报之前，没有收到任何「备份失败」「备份过期」邮件，也没有其他 `[ury-server]` 开头的邮件。
- 结论：上传第 1 次返回 501、第 2 次成功的这一次备份，没有触发失败邮件（只观察了这一次）。
- 501 的原因仍然没有查清（怀疑是服务器上的 rclone 版本较旧，**没有验证**）。

**第 18 步（2026-11-26，08:00 自动日报）**

- 08:00:03 收到（cron 准时）。内容：
  - 可用内存 5526 MB，交换区 0 MB，磁盘 14%；
  - 最近一次备份 4 小时前（备份 03:30 完成，08:00 时约 4.5 小时，显示的是向下取整的数）；
  - 没有停止的服务；
  - SSD 寿命已用 4%，累计写入 19.6 TB，自检 `PASSED`；
  - Integrity Errors 7（基线 7），Available Spare 75%（基线 75%），意外断电 63（基线 63），Critical Warning `0x00`；
  - LAN 地址与 `.env` 一致；
  - 「Tunnel 检查：已关闭」；
  - `deploy_check`：0 failed、6 warnings。

**还没有验证的**

- 本机保留 14 天、R2 保留 90 天的清理逻辑还没有真正触发过（备份才 3 份，都没过期）。
- 日报里的「昨天可用内存最低的一小时」取的是前一天整份健康日志（手工运行的记录也算，依据是读代码，没有在服务器上核对日志）。2026-11-26 这封日报只能覆盖 2026-11-25 开始记录以后的时段（其中 cron 的记录从 12:05 起），不是完整的一天。

### 8.4 还没做的（第 3 批起）

备份到 R2 并在另一个环境恢复（第 7 节）、~~`health.sh`~~ / `stability_report.sh` / ~~cron / 邮件~~的安装（`operations.md` 第 1 节）、冷启动和断电后的自检（第 6 节后半；上线计划第 18 项）、浏览器里用三个账号的功能检查（H 步：H1～H6 已做，见 8.9；**H7 收银关班没做**）、SSH 密码登录已关闭（见 8.12）。（`vm.swappiness`、自动安全更新已经就绪，见 8.3.1；休眠 target 不 `mask`；`consoleblank` 暂不设。）每一步写数据、改网络、删文件的，先列出清单并得到确认。

# 1.9.0 运维说明

## 使用变化

- 借用页支持搜索、分类、库存筛选，在库卡片可再次点击“已加入”移出借用单。点击名称或图片查看完整信息。移动端底部是借用单入口。
- 设备管理菜单包含工作台与器材管理，审批菜单包含借出和归还。右上角头像下按权限显示个人中心、账号、配置和日志。
- 申请人从“我的订单”进入未交付订单。超级管理员还可以从“审批 → 借出审批 → 待交付”进入。线下核实未交付后才能取消。已有任意交付记录或库存状态不一致时拒绝整单释放。审批记录保留，取消写入审计，相关人员按通知开关收到提醒。
- 邮件总开关关闭时同时禁止手工测试邮件。在站内通知开启时，站内通知继续工作。
- 管理员停用或降级前需要完成在用器材和待审批任务交接。

## 首次部署和升级

首次使用空数据库时，设置独立的 `SUPER_ADMIN_PASSWORD`，长度至少 12 位。已有用户的数据库不会补建默认管理员。前后端同源时不需要额外跨域配置。跨域访问需通过 `ALLOWED_ORIGINS` 设置完整来源，用英文逗号分隔。

从已核验的发行提交把 `scripts/update-equipment-app.sh` 和 `scripts/deploy_support.py` 一同安装到运行目录及源码目录之外的 root 专用目录。沿用 [部署说明](server-update.md) 中的目录和服务约定。先通过 `EQUIPMENT_EXPECT_COMMIT` 固定经过测试的完整提交号，同时设置 `EQUIPMENT_PREFLIGHT_ONLY=1` 做停服前预检。确认后取消预检变量再发布。预检读取 Git 提交关系、现网数据库版本和目标迁移链，不执行目标迁移代码。

数据库迁移 `7a4d2e901bc6 → a9d2e80872bc` 只增加 `pending_file_deletions` 表。已提交的过期照片清理在下一事务执行，磁盘删除失败的任务留待下次重试。应用清理开关关闭时暂停重试。回退前先停止应用并核实队列表为空，使用新版本 Alembic 降至旧版本，恢复同一次发布保留的应用目录和配置，复核上传目录链接、文件和就绪状态。队列表非空时禁止直接降级。发生业务写入后不要直接覆盖旧数据库。

## 定时备份

适用于 Ubuntu、本机 PostgreSQL、独立上传目录和既有 systemd 环境文件。核对脚本路径后，把 `scripts/daily_backup.py` 安装至 `/usr/local/lib/equipment-backup/`，目录仅 root 可写。把同目录的 service 和 timer 文件安装到 `/etc/systemd/system/`。先执行 `systemctl daemon-reload` 和 `systemctl start equipment-backup.service`，检查存档后再执行 `systemctl enable --now equipment-backup.timer`。

每天北京时间 02:15 生成自定义格式 PostgreSQL 导出、上传文件和应用环境配置。与发布共用排他锁。失败会延时重试，最近 14 个成功副本存放在 `/opt/equipment-app-backups/daily/`。清理只适用于带本任务完成标记的专用目录。用 `journalctl -u equipment-backup.service` 检查执行情况。

恢复时校验清单里的数据库和压缩包摘要，在隔离库执行 `pg_restore --exit-on-error --no-owner --no-privileges`，逐项核对上传文件摘要。环境文件含私密配置，禁止提交到仓库。按清单的提交号准备应用，确认迁移和邮件开关后再切流。定期从云备份另行恢复验证，单机副本不能覆盖主机级故障。

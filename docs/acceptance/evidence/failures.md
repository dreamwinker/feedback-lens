# 未通过的运行与复验

以下为运行摘录和定位记录，已去掉完整堆栈、本机用户目录及连接配置。环境失败与 pytest 结果分别记录。

|阶段|触发方式|实际观察|处理与回归|
|---|---|---|---|
|A0|启动 Docker Desktop 再查询服务端版本|Docker Desktop is unable to start|保留 Compose 配置，未验证其启动。改在回环地址启动临时 PostgreSQL 16.2，见 A0-pg.txt|
|A0|初版 pg_ctl 直接接 PowerShell 管道|数据库日志已 ready，启动脚本仍等待。人工停止该临时实例后迁移报 connection refused，pytest 未开始|仅等待 pg_ctl 进程退出，迁移、检查及 6 个用例完成，服务正常停止|
|A0|初次运行 SQLite 测试|6 通过，21 条 SQLAlchemy Result.tuples() 弃用警告|直接解包 Row，复跑见 A0-sqlite.txt|
|A1|首版 scripts/browser_demo.py 使用子进程启动 Uvicorn，随后 terminate 和 wait|8 项交互检查完成，但清理 browser.db 报 PermissionError [WinError 32]，进程退出码 1。本轮整体失败|改为在同进程线程启动，设置 should_exit，等待线程结束后 db.dispose() 再离开临时目录。保留原交互检查并新增首次确认与零分母。见 A1-browser.txt|

另一次实际启动失败发生在 Windows PowerShell 的无配置启动环境，Get-FileHash 报 CommandNotFoundException，尚未启动服务。依赖清单校验改用 Python hashlib，复跑同一启动入口，首页 HTTP 200，见 A1-start.json。

另有主动注入失败的用例，断言拒绝或回滚才算通过。test_rollback 模拟标签读取失败，test_missing_label_stops_output 模拟低分主问题丢失，test_revision_and_stale_preview 模拟过期预览。

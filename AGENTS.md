# 字幕工具工作指南

## 按改动定位

- Windows Flutter 界面在 `desktop/lib/`。窗口看 `main.dart`，主面板和对话框看 `dashboard.dart`、`dialogs.dart`。联调时对照 `backend.dart` 和 `subtitle_app/desktop_backend.py` 的事件协议。
- `subtitle_app/pipeline.py` 串联转录、翻译与封装。转录看 `transcriber.py`，翻译编排和备份看 `translator.py`，模型请求看 `translation.py`，增量断点看 `checkpoints.py`，字幕时序看 `srt_utils.py`，封装看 `muxer.py`。
- 安装、依赖和维护按需查 `README.md`、`docs/开发与维护.md` 和 `tools/requirements.txt`。修改用户可见行为时同步相关文档。

## 保持的行为

- 主队列按本批路径处理 `file_completed`。成功及重试跳过均逐项移除并发布队列，失败、停止和未完成项保留。避免重复事件或旧批次结果影响其他任务。
- 翻译只通过 `local_service.translation_endpoint()` 使用本机服务，不引入外部端点或凭据。默认配置维护在 `subtitle_app/config.example.json`。保护用户媒体、已编辑字幕、已有输出和备份。
- 沿用现有 Python 命名、类型标注与模块日志风格。保留已有修改，不提交个人配置、模型、缓存或日志。未经授权不提交、推送或发布。提交说明保持简短，PR 交代行为、验证和限制，界面变更附可用截图。

## 按风险验证

在仓库根目录优先运行受影响的 unittest。主队列回归看 `tools/tests/test_bug_regressions.py`，翻译编排可运行 `python -m unittest tools.tests.test_translator`。跨模块或回归范围不明时再运行 `python -m unittest discover -s tools/tests`。提交前检查 `git diff --check`。

测试隔离配置、缓存和输出，模拟网络、模型加载、服务启动与媒体子进程。翻译编排测试将 `translator._BACKUP_DIR` 指向临时目录，不使用生产备份或真实用户媒体。

Flutter 改动在 `desktop/` 下运行 `flutter analyze` 并检查实际界面。依赖变化时执行 `flutter pub get`。根目录启动器依赖 `flutter build windows --release` 产物，仅启动器源码变化时重建 `tools/build-launcher.ps1` 对应的启动器。

# AutoGMX 项目交付

用户已授权每次完成 AutoGMX 实现改动后自动交付。通过相关测试后，提交和推送本次发布的改动到 `zyj030306-afk/AutoGMX`，生成版本化源码 ZIP 和 SHA-256 校验文件，并上传到对应的 GitHub Release，无需逐次请求确认。

- 使用 `packaging/versioning.py` 同步版本。为新版本准备 `docs/updates/vX.Y.Z.md`，保留原有版本的标签和发布记录。
- 源码提交进入 `main`。从发布标签对应的 Git 提交导出干净源码，使用 `packaging/build_release_archives.py --source-only` 生成源码包，并验证解压内容与必需入口。需要同时交付 Linux TAR.GZ 时，使用项目的 Linux 打包入口。
- 更新仓库首页和最新发布的下载入口，确认发布标签、附件及校验值一致。交付时提供 GitHub Release 和本地源码包链接。

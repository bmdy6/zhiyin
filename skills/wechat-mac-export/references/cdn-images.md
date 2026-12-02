# 从微信CDN补取完整图片

## 执行

先按主技能取得并验证当前数据库快照。在 export 参数中加入 --account-dir 与 --download-images；使用 --chat、--since、--until 限定已授权会话和批次。已有完整本地图片直接使用，仅缩略图或缺失的图片才联网补取。默认命令仍保持离线。

默认从当前微信容器的 app_data/net/cdncomm/cdninfo_new.cache 读取配套CDN配置；异机副本通过 --cdn-cache 指定已有授权副本。默认客户端协议版本在macOS微信4.2.1验证，其他版本先验证，不保证通用；需要时用 --cdn-client-version 显式指定。

例：在原有 export 命令后附加 `--account-dir /path/to/xwechat_files/account --download-images --chat exact-conversation-id --since 1700000000 --until 1700003600`。

## 数据与验收

- 消息XML里的附件标识和AES参数仅供当前下载；JSONL、Markdown、日志不输出AES密钥、CDN授权参数或可复用fileid。请求仅发往固定HTTPS微信官方CDN，不使用第三方代理接口，不跳过TLS验证，不跟随重定向。
- 自动按连续加密字节范围下载，校验响应状态、范围、总大小、AES填充及图片格式，最多64MiB。错误单列full_image_error，保留本地缩略图证据，不冒充完整图。
- 文件保留CDN加密源 `.cdnenc`、解码图像原始字节与查看版本，采用SHA-256命名和去重。CDN可能把消息中的HEVC/WXGF转成JPEG；message_md5_match如实记录，不能把不同表示称为同字节文件。JPEG结束标记后的应用元数据原样保存。
- download_quality=mid 表示微信常规完整图，high表示消息有高清附件引用；没有高清引用时不声称恢复相机未压缩原件。full/high计数之外还要逐张打开并核对实际分辨率与文字可读性。
- 汇总images_full、images_high、images_thumbnail、images_download_failed，逐条核对消息ID、附件ID与来源哈希。临时明文数据库由原有导出流程清理。
- 配套CDN授权过期或服务拒绝时如实报告下载失败；不重新登录其他协议服务、不重签微信、不改SIP，不把凭据发送到第三方平台。

## 整理题照

导出完成后继续 wrong-question-import：历史原图归档与消息/题号关联、逐页读图核对和去重、完整题干及选项、按数学-0004标准制作SVG、knowledge MCP受保护写入与回读。不能以下载成功代替逐题整理验收。

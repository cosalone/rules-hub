# 维护与重新生成

日常只编辑 `custom/` 下四个 `.list` 文件。在线规则地址变化时修改 `upstream.json`。分流策略或顺序变化时修改 `routing.json`，不要把整份私有 YAML 上传。

## 本地命令

Python 3.10+，仅使用标准库。MRS 解码使用已经安装的 Mihomo：

```powershell
python fetch_upstream.py --mihomo "D:/Program Files/Clash Verge/verge-mihomo.exe" --refresh
python build.py --fetch-asn
python build.py --check
python verify.py --mihomo "D:/Program Files/Clash Verge/verge-mihomo.exe" --sing-box-ssh vps
python publish_guard.py
```

首次发布时，本地另使用 `--baseline` 比较原规则顺序和匹配结果，用 `--private-profile` 比对订阅及密钥。这两个输入仅保存在本机，不属于仓库文件。

## 特殊规则定位

`routing.json` 记录生成后的完整分流顺序。四个文件汇总了原本交错的规则，因此下面几处使用定位条件：

- `Custom-Direct` 自定义域名处排除 Steam 定位条件；游戏下载处仅匹配 steamcontent.com。
- `Custom-AI` 前部仅匹配 withpersona.com；Copilot 处匹配其余 AI 自定义内容。
- `Custom-Google` 前部仅匹配 midoki.net；Google 处匹配其余 Google 自定义内容。

修改这些例外的作用范围时，规则源和定位条件需要一起改。删除源文件中的某条规则后，规则集成员检查会使相应定位引用不再命中；定位条件自身不会绕过远程列表生效。

改动常规规则只需要编辑列表。改动跨端策略名称、例外定位或规则顺序后，需要重新接入各端的完整规则段，因为远程列表负责更新匹配内容，客户端配置负责决定优先级和策略。

## 失败处理

任何上游下载、MRS 解码、生成、凭据检查或内核解析失败，Actions 停止提交，保留上一版远程规则。先检查 Actions 错误，再修复对应来源。不会把下载失败的列表清空后发布。

已固定 CI 使用的 Mihomo 版本及官方发布包 SHA-256；升级转换器时同时更新 workflow 中的版本和校验值。

普通代理自定义文件在原自定义代理位置引用。本地专用连接例外不纳入本仓库或跨端路由。

## 小火箭单节点输出

`shadowrocket/full.conf` 是手机的单链接完整配置，`shadowrocket/rules.conf` 是同内容规则片段。小火箭统一使用内置 DIRECT／PROXY／REJECT，所有原代理策略映射为 PROXY，并使用首页当前节点。`required-policies.json` 中的专用策略名称用于其他客户端，小火箭不需要建立这些分组。

# 统一分流规则

以个人 OpenClash YAML 的分流规则为依据，维护四个自定义文件，同时转换该 YAML 已有的全部 72 个公共在线规则来源。各端从本仓库拉取规则更新。

## 以后编辑哪里

| 文件 | 原有分配 | 初始条数 |
| --- | --- | ---: |
| [Direct.list](custom/Direct.list) | 国内直连 | 8 |
| [Proxy.list](custom/Proxy.list) | Proxy | 18 |
| [AI.list](custom/AI.list) | AI | 8 |
| [Google.list](custom/Google.list) | Google | 3 |

在 GitHub 打开对应文件 → 编辑 → 每行增加一个匹配条件 → 保存。文件中不填写末尾策略名称。例如 AI 文件加入 `DOMAIN-SUFFIX,example.com`，各端仍交给 AI 策略。`#` 开头是注释。普通代理、AI 和 Google 分别维护。

保存后，Actions 自动更新小火箭、sing-box、Clash Verge 对应文件；公共上游规则还会每天自动拉取一次，计划时间为新加坡时间 03:20。各端的集合更新间隔设置为 24 小时，也可手动刷新。各端读取相同源规则，刷新时刻由各自客户端决定。

## OpenClash 主 YAML

主 YAML 使用四个 `Custom-*` 提供者，引用 `custom/` 下的原始文本。公共在线规则继续使用原先 MRS 来源，拒绝规则及最终兜底保留。添加提供者的片段见 [openclash/custom-providers.yaml](openclash/custom-providers.yaml)。

可直接复制的地址：

```text
https://raw.githubusercontent.com/cosalone/rules-hub/main/custom/Direct.list
https://raw.githubusercontent.com/cosalone/rules-hub/main/custom/Proxy.list
https://raw.githubusercontent.com/cosalone/rules-hub/main/custom/AI.list
https://raw.githubusercontent.com/cosalone/rules-hub/main/custom/Google.list
```

原配置中的Steam 下载、midoki 和 withpersona 分处不同位置。主 YAML 用逻辑条件保留这些优先级，维护入口仍为四个文件。需要调整这些例外的匹配范围或位置时，按 [MAINTENANCE.md](MAINTENANCE.md) 同步调整 `routing.json`。个人专用连接例外只写在本机 OpenClash，公共配置不包含该项。

## Clash Verge

[clash-verge/rules.yaml](clash-verge/rules.yaml) 包含全部 76 个提供者与完整规则顺序，可作为合并片段使用。将 `rule-providers` 合并到现有配置，替换 `rules`，保留节点、订阅、DNS 和策略组。上游继续使用原生 domain／ipcidr MRS 格式，以保持 DNS fake-IP 过滤器的规则集行为。该片段没有节点信息，不能作为独立完整配置连接。

本机另提供完整的 Clash Verge 配置，保留原订阅供本机导入。原 OpenClash 的 `smart` 扩展在普通 Mihomo 中改用 `url-test`，原策略组名称和分流目标保留；节点选择算法随之改为延迟测试。

## 小火箭 Shadowrocket

使用 [shadowrocket/rules.conf](shadowrocket/rules.conf) 中完整的 `[Rule]` 段替换现有配置的规则段，保留已有订阅和代理分组。规则引用本仓库的四个自定义列表和在线规则转换列表，最终策略仍为原来的“漏网之鱼”。所需策略名称见 [required-policies.json](required-policies.json)；先在小火箭中把这些策略组对应到自己的节点。`国内直连` 策略组应指向内置 DIRECT，其他组沿用原用途。

已将 `NETWORK` 改为小火箭的 `PROTOCOL`，IPv6 地址规则使用小火箭的 `IP-CIDR` 写法，保留 IP 规则的 `no-resolve`。**`SRC-IP-CIDR`、`DOMAIN-REGEX` 和上游中的 `SRC-PORT` 保留原始条件，没有删除或扩大匹配，但需要在实际小火箭版本上确认支持；逻辑规则内嵌远程 RULE-SET 也需要设备确认。** 详细位置见 [compatibility.json](compatibility.json)。当前未执行 iPhone 实机导入及新连接分流测试。

规则集更新：配置 → 使用配置／编译配置，或开启配置自动更新。

## sing-box

[sing-box/route.json](sing-box/route.json) 包含完整 `route`，引用全部 76 个 JSON 规则集，并保留逻辑拒绝、特定端口和原顺序。需要 sing-box 1.11+（本次使用 1.14.7 校验）。将 `rule_set`、`rules`、`final` 合并到已有 route；如果原配置已有入站专用路由，应先保留该部分，再接入本文件的通用路由。

`outbound` 标签保留“国内直连”“Proxy”“AI”“Google”等原策略名称。已有出口标签不同时，在接入时建立对应出口或映射标签；远程规则集不创建节点。设备源 IP 例外只有在程序实际收到该源地址时才会匹配。

上游 ClaudeAI 中的 `IP-ASN,399358` 已转换为 RIPE RIS 公布的当前 ASN 前缀，每次构建刷新。这是前缀快照，与其他设备 ASN 数据库可能有差异。其他条件逐条转换，未遗漏规则。各端 DNS 解析机制不同，本文件不覆盖设备原 DNS；实际连接测试应同时检查域名和 IP 规则。

## 验证与隐私

初始验证覆盖：72 个上游下载与 MRS 解码、四个自定义文件、3232 个匹配案例的改造前后策略比较、Mihomo 全量真实列表解析、sing-box 全量规则集编译与完整 route 检查。策略比较检查的是原 YAML 与改造后的规则顺序；各端连接行为还取决于实际 DNS 和入站元数据。小火箭需设备端确认上述写法。

本仓库仅发布分流规则、公共上游地址、转换脚本和不含凭据的接入片段。完整 YAML、订阅链接、节点口令、面板密钥及个人专用连接信息留在本机，不进入公开源文件、生成文件或测试样本。通用 Private／Private-IP 局域网规则集保留，家庭 NAS 专用规则只写在本地 OpenClash。

发布前执行 `publish_guard.py`：按文件白名单检查凭据特征；本机首次发布还与本地订阅及密钥逐项比对。不要把完整客户端配置复制到本仓库中。

## 上游与格式依据

72 个来源的地址、类型见 [upstream.json](upstream.json)，下载状态和哈希见 [upstream-health.json](upstream-health.json)。转换数据归各上游作者所有；本仓库保留来源链接，不将第三方规则归为个人原创。已有 `CustomDirect` 是 Aethersailor 的在线规则，`Custom-Direct` 才是本仓库的个人直连规则。

- [Mihomo 规则集合](https://wiki.metacubex.one/config/rule-providers/)
- [sing-box 规则集](https://sing-box.sagernet.org/configuration/rule-set/)
- [Shadowrocket 文档](https://github.com/LOWERTOP/Shadowrocket/wiki)
- [RIPE announced-prefixes API](https://stat.ripe.net/docs/data-api/api-endpoints/announced-prefixes.html)

本地专用连接例外只保留在本机 OpenClash，不纳入公共列表、其他客户端规则或测试样本。

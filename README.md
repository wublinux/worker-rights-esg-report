# WhistleBridge · 鸣桥

一个面向员工、工会、公益组织和调查者的本地 Web 工具与 Codex/Agent Skill：把劳动权益、人权、ESG 披露及上市监管线索整理成可核验、可脱敏、与渠道权限相匹配的中英文投诉包。

它不是“把指控群发给所有客户”。它实现的是：一键生成完整申诉包，逐个渠道核验，逐个收件人确认后才允许发送。这样既保护员工，也降低失实指控、隐私泄露、报复和垃圾邮件风险。

## 能做什么

- 将每项陈述标为已核实、当事人陈述、已有佐证、存在争议或未核实；
- 建立证据索引、文件哈希、隐私和报复风险清单；
- 先匹配中国本地劳动维权，再研究海外买方、德国 BAFA、OECD NCP 和人权渠道；
- 接受公开客户信息、出口市场、产品流向、第一手工作知识等合理关联线索，不要求员工取得涉密合同；
- 将关联标记为“合理线索”或“已确认”，请收件方利用其非公开采购记录自行核查；
- 为每个渠道生成单独的中英文邮件或网页表单文本；
- 通过 SMTP 发送邮件，但必须精确确认案件 ID 和逐个批准收件人；
- 检测草稿或 manifest 在审阅后是否被改动。

不会自动提交第三方网页表单，不会抓取地址，也不会 BCC 群发。港交所、香港证监会等渠道只有在问题类型和隐私条件匹配时才会生成专用材料。

## Docker 一键启动

像运行一个 npx 工具一样，直接启动公开镜像：

```bash
docker run --rm --name whistlebridge \
  -p 127.0.0.1:8787:8787 \
  -v whistlebridge-data:/data \
  ghcr.io/wublinux/whistlebridge:latest
```

然后打开 http://127.0.0.1:8787 。案件和生成的投诉包保存在本机 Docker volume 中。

如需设置本地访问令牌：

```bash
docker run --rm --name whistlebridge \
  -p 127.0.0.1:8787:8787 \
  -e WHISTLEBRIDGE_WEB_TOKEN='choose-a-long-random-token' \
  -v whistlebridge-data:/data \
  ghcr.io/wublinux/whistlebridge:latest
```

克隆仓库后也可以一条命令本地构建：

```bash
docker compose up --build
```

Web 版提供事件录入、问题分类、渠道匹配、投诉包生成、ZIP 下载和邮件预览/发送。为避免网络接口读取设备文件，Web 版只接收文字与网址；需要加入本地证据附件时使用 CLI。

## 为什么不要求供应链合同

采购合同、订单号和具体供货工厂往往属于企业内部信息，普通员工无法取得。Skill 只要求说明一个善意、合理的投递依据，例如企业公开客户名单、出口地区、产品配套信息、可信贸易数据，或员工在工作中直接了解到的客户线索。投诉中会明确说明该关联尚未由举报人确认，并请求收件企业查询其内部采购系统。

完全没有可解释关联的企业仍不会被列为收件人，避免无差别群发削弱真正投诉的可信度。通用虚构示例位于 [assets/generic-export-worker-case.json](assets/generic-export-worker-case.json)。

## 港交所与香港证监会

- 港交所投诉表用于潜在或新上市申请人、上市发行人等上市事项。劳动事件本身不是上市投诉；需要指出具体上市文件、ESG 报告、公告、重大遗漏或上市规则问题。港交所表单要求身份和联系方式，并要求同意将个人资料披露给相关外部方，包括被投诉方。
- 香港证监会处理公开发售、市场失当、证券法下的上市公司不当行为、收购及中介人问题。它接受匿名投诉，但匿名投诉人一般只会收到收件确认，不会获得后续进展。它不处理普通劳动纠纷，也不能裁定赔偿。

## 安装为 Codex Skill

将仓库克隆到 Codex skills 目录：

```bash
git clone https://github.com/wublinux/whistlebridge.git ~/.codex/skills/whistlebridge
```

也可以把整个目录交给支持 SKILL.md 的 Agent 使用。

## 使用

复制模板并只填写脱敏数据：

```bash
cp assets/case-template.json /safe/private/location/case.json
python3 scripts/report.py validate --case /safe/private/location/case.json
python3 scripts/report.py prepare --case /safe/private/location/case.json --out /safe/private/location/complaint-package
```

先审阅 risk-review.md、recipient-plan.md、evidence-index.csv 和 drafts 目录。网页表单必须人工提交。邮件可以先做发送预览：

```bash
python3 scripts/report.py send \
  --manifest /safe/private/location/complaint-package/manifest.json \
  --confirm exact-case-id \
  --approve-recipient exact-recipient-id
```

确认无误后设置 SMTP 环境变量并显式增加 --send：

```bash
export WHISTLEBRIDGE_SMTP_HOST='smtp.example.org'
export WHISTLEBRIDGE_SMTP_PORT='587'
export WHISTLEBRIDGE_SMTP_SECURITY='starttls'
export WHISTLEBRIDGE_SMTP_USERNAME='reporter@example.org'
export WHISTLEBRIDGE_SMTP_PASSWORD='use-an-app-password'
export WHISTLEBRIDGE_FROM='reporter@example.org'

python3 scripts/report.py send \
  --manifest /safe/private/location/complaint-package/manifest.json \
  --confirm exact-case-id \
  --approve-recipient exact-recipient-id \
  --send
```

每个收件人都需要独立的 --approve-recipient 参数。单次最多五个，不支持 all。

## 测试与校验

```bash
python3 -m unittest -v scripts/test_report.py
python3 ~/.codex/skills/.system/skill-creator/scripts/quick_validate.py .
```

项目只使用 Python 标准库。

## 安全提示

- 不要把真实案件 JSON、证据、邮件草稿、SMTP 密码或身份对应表提交到 Git。
- 邮件账号、附件元数据和叙事细节仍可能暴露身份；“匿名”不是保证。
- 默认只绑定 127.0.0.1。不要把 Web 端口直接暴露到公网；多人或远程使用时必须设置访问令牌并增加可信反向代理认证。
- 海外 ESG 渠道不能替代劳动监察、仲裁、法院或律师，也不会暂停国内时限。
- 渠道注册表只是起点。每次提交前必须重新打开官方页面核验地址、范围和隐私条款。
- 本项目提供信息整理和流程工具，不构成法律意见。

## 主要官方渠道来源

- 中国 12333：https://12333.gov.cn/portal/index
- OECD NCP：https://www.oecd.org/en/networks/national-contact-points-for-responsible-business-conduct.html
- 德国 BAFA：https://www.bafa.de/DE/Lieferketten/Beschwerde_einreichen/beschwerde_einreichen_node.html
- 联合国特别程序：https://spsubmission.ohchr.org/
- BMW：https://www.bmwgroup.com/en/sustainability/menschenrechte.html
- Volkswagen：https://www.volkswagen-group.com/en/our-whistleblower-system-16041
- Mercedes-Benz：https://group.mercedes-benz.com/sustainability/society-governance/compliance-integrity/bpo.html
- Renault：https://www.renaultgroup.com/en/responsability/for-a-shared-ethics/
- 港交所上市事项投诉：https://www.hkex.com.hk/global/exchange/~/link.aspx?_id=ae28c80edf3e42f586d310a09a99e56c&_z=z%3Fsc_lang%3Dzh-HK
- 香港证监会投诉：https://www.sfc.hk/TC/Lodge-a-complaint/Against-intermediaries-and-market-activities

## License

MIT

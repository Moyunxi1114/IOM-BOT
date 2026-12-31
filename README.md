# IOM-BOT（Idle Obelisk Miner 自动挂机助手）

Windows 桌面挂机工具：自动操作手游 *Idle Obelisk Miner*（BlueStacks 模拟器）。截屏、点击、滑动全部走 `adb`，不占用电脑键鼠，模拟器最小化或放后台也能跑。

- 当前版本：**v1.05**（IOM-BOT，独立工程 `F:\IOM-BS-BOT`；旧版助手 v1.31 不互通）。
- 技术栈：Python 3.14 + PySide6（浅樱粉侧栏）+ OpenCV 模板匹配 + RapidOCRLite + curl_cffi（Codes 抓取 Wiki）+ QSystemTrayIcon；PyInstaller 目录版（`--onedir`）打包为 `IOM-BOT.exe`。

![方案 B · 运行日志页](docs/preview.png)

## 功能摘要

| 分支 | 脚本 | 说明 |
|---|---|---|
| 挂机 | AutoFarm | 自动切层刷资源（⚙ 统一固定 580×407 参数窗：顶部共用模式下拉 雕像 / 观星 / 黑洞，下方固定两行专属设置 + 底部动态说明——雕像：只缺钻石去向 + 第二行雕像进度实时区（W1/W3/W4 动态跟随）/清除提示；观星：刷取资源/升级星星子模式 + 第二行阈值或只读升级方式；黑洞：自动/手动 Feed + 资源补齐顺序；Game JSON 统计同步、无人机套装/最优楼层切换、资源阶段末尾自动切换 Auto 炸弹（Bar 用推荐炸弹，Vein/Star 用 `Veinmorpher (G)`）、观星刷取资源只跟随 + Wish、升级星星红底连续升级、黑洞数值反查与 Feed；默认关闭；Contract 升级项由用户手动购买；本次参数窗统一版式/固定尺寸仅离线与离屏验证，实机待复验） |
| 挂机 | Card | 抽卡牌（OCR 提示框文字；无参数；本次清理出现 10/10 卡牌时自动进 Cards 合成/升阶） |
| 挂机 | Store | 商店免费礼包领取（绿色填充达标自动点 Freebie Claim） |
| 挂机 | Lootbug | 清理 Lootbug（⚙ 漂移阈值，按 Lootbug 计数） |
| 挂机 | Founder&Lootfrog | 固定网格点击（无参数） |
| 挂机 | Bomb | 按队列投弹（⚙ 队列编辑 13 种可重复 + 发完关闭面板） |
| 挂机 | Drone | 无人机（⚙ 升级 / 买油 / 燃料三开关） |
| 间隔 | Obelisk | 方尖碑长按（无参数；长按 = Fight Duration + 1 秒、冷却按 Fight Duration 自动算；长按结束读本场伤害与剩余血量，在详细日志里给出预计还需约 N 次；仅间隔，不参与挂机） |
| 间隔 | Event | 活动礼包拾取（⚙ 拾取模式；gift 模式每段执行间隔只进一次检查，无复查/沉寂） |
| 间隔 | Arcanist | 奥术师资源切换（无参数） |
| 间隔 | Codes | Wiki 兑换码自动兑换（⚙ 检查间隔 1–24 小时，默认 6；首次全量试兑 Wiki Reward Codes，之后每轮抓新码进游戏输入；状态存 `logs\codes-state.json`） |

**工具（工具页小工具）**

| 工具 | 说明 |
|---|---|
| relics刷新 | 挂机空档空闲时自动打开 Relics，重抽宝箱（200 钻石/次）并重新开启，直到 Divine 档 Your Average ≥ 1/分母（默认 15000，只填分母）即达标；达标或出错后自动关掉开关并写回 `config.json`，由你决定何时再打开 |
| 重生 | 挂机空档空闲时循环（卡片标题「重生」，`config.json` 的 `tools.rebirth.enabled`）：进空档先回主界面校对无人机 5 套（Bomb Bear / Chain Bomber / Midas / Elixir / Void，一致跳过）、确认/打开楼层 Auto、确认自动炸弹为转换炸弹（Transmuter Bomb (G)）；之后每 60 秒一轮：Upgrades 两轮 Buy All（逐击确认变色、被吞自动补点，确认后等结算稳定）→ 进 Contracts 保证 Buy Max 后不滚动点当前屏亮红可买升级项（买满自动隐藏继续下一个，点数不足转暗即停本轮）→ 回主界面出现 World Quest（= 已到世界4）就 底部菜单→Prestige 点两次 重生 → 回主界面；一直循环到手动关/暂停/出错自动关；空档小结只记「重生 N 次」 |

- 循环：只保留 **无限循环 + 执行间隔**（间隔分钟/秒在脚本配置页「执行间隔 ⚙」改）；取消重复次数/持续时长。
- 暂停保护：界面手动暂停满 10 分钟托盘提醒 1 次，满 20 分钟再提醒并在 10 秒后自动继续（`config.json` 的 `pause_remind_minutes` / `pause_resume_minutes`，0 = 关闭对应行为；`--ctl` 暂停不参与）。
- 界面：无边框主窗 + 四页导航（运行日志 / 脚本配置 / 工具 / 设置）+ 日志卡标题行「当前日志/历史日志」「精简/详细」状态切换胶囊 + 底部状态条 + 右栏卡片；无任何全局快捷键。
- 日志：着色分类（card / gift / 异常 / 轮次 / 退页 / card 未识别）、按结构化 `kind` 筛选的精简进度（轮次/空档小结、启停、异常、gift 拾取、card 标红；精简时脚本/chip 置灰）、轮次/空档小结、脚本筛选、三 chip（card / gift / 异常）、搜索（`|` 多词）、单行工具卡、清空当前视图 / 清除历史视图、自动滚动、历史日志增量合并（只保留最近 7 个自然日）、15 分钟统计、最新提示框缩略图。
- 诊断留痕（AI 排障）：失败/异常现场写同名三件套 `.jpg` + `.json`（动作 40 条、最近日志 60 行、状态/detail/marks）+ 可选 `_draw.jpg` 标注图。
- 自愈：掉线重连 / 模拟器重启、画面冻结强杀重开、进程退出拉起（详见 `docs/技术说明.md`）。
- 配置：`config.json`（schema `version: 2`）；损坏时告警并用默认临时运行，首次保存前备份原件到 `logs\config-backup\`。

## 目录结构

```
F:\IOM-BS-BOT\
  IOM-BOT.exe、_internal\        打包产物（不入库，PyInstaller 生成）
  LICENSE、README.md、使用说明.md、AGENTS.md（本地 AI 任务说明书，不入库）
  config.json                    运行期生成（不入库，缺失时按默认值自动生成）
  iom_bs\                        源码包（__main__、control、param_schema、config、script_registry、contracts、game_json、best_floor、statues、stargazing、logbus、diag、device、vision、ocr、card_text、card_combine、codes、app）
    assets\                      app.ico（窗口/托盘图标）、chevron_down.svg（下拉框箭头）、card_catalog.json（卡牌目录）
    engine\                      scheduler（Engine 调度线程）、state、recovery、recognizers\、scripts\、tools\（小工具流程）
    ui\                          theme、main_window、tray、log_model、pages\、widgets\
  data\                          AutoFarm 静态数据表（statue_costs.json、stargazing_data.json、best_floor_data.json）
  models\rapidocr\               OCR 外置模型（不打包进 EXE）
  templates\                     模板与子目录（essence / event / LootbugCounterDigits）
  tools\pack_entry.py            打包入口（PyInstaller 用；源码运行用 python -m iom_bs）
  tools\旧残留盘点.py             只读残留盘点
  docs\                          技术说明.md、screenshots\、preview.png
  logs\                          运行期生成（run-YYYYMMDD.log 只保留最近 7 天、card-shots、config-backup 只保留最近 5 份、freeze-dump、crash.log、codes-state.json、game-stats.json、autofarm-state.json）
```

## 运行与打包

- 直接运行：双击 `IOM-BOT.exe`（目录版，首次启动会加载 `_internal\`）。
- 源码运行：`C:\Users\Administrator\AppData\Local\Programs\Python\Python314\python.exe -m iom_bs`（在 `F:\IOM-BS-BOT` 下）。
- 重新打包：见 `docs\技术说明.md`「11. 重新打包」；产物复制到根目录，`config.json`、`templates\`、`models\`、`logs\` 保持原位。

## 文档索引

- `使用说明.md`：用户向（运行前提、界面与选项、脚本效果、常见问题）。
- `docs\技术说明.md`：维护向（结构、契约、配置、日志、界面、调度、识别器、自愈、打包、维护约定）。
- `AGENTS.md`：给 AI 的任务说明书（本地文件，不入库；工作流、权限、完成标准）。
- `docs\screenshots\`：四页真实界面截图（运行日志页 / 脚本配置页 / 工具页 / 设置页）。

## 版本历史

- **v1.05**（2026-12-29）：AI 控制通道（`--ctl`）扩展为全软件语义控制面：新增 `start / stop / quit / show / hide / page / config dump`，脚本 `scripts enable / set / order / clear-records`，执行间隔 `interval`，工具 `tools set`，设置 `settings set`（含开机自启动），日志视图 `log mode / compact / clear`；`pause / resume / status` 保留并改回统一 JSON（`status` 含运行快照字段）；客户端按 argv JSON 传输（带空格的路径/炸弹名不拆散），回包 JSON 写 stdout 与 `logs\ctl-result.txt`，退出码 0/1/2/3；写操作在运行日志记一行「AI 控制：…」。新增 `iom_bs\control.py`（命令解析分发，纯逻辑）与 `iom_bs\param_schema.py`（脚本参数/工具/设置范围与枚举唯一来源，参数窗与控制通道共用，启动检查 `param_schema_issues()`）；新增接入标准：AI 控制通道是界面操作全量镜像，新增脚本或界面按钮/开关/输入项/页面必须同步接入 `--ctl` 并更新技术说明 §6 命令对照表；界面外观不变，重出带 v1.05 徽章的四页截图与 `preview.png`。同日同版本重打包：新增 AI 诊断留痕与 `--ctl export-diag` 诊断包（失败现场三件套 `.jpg/.json/_draw.jpg`、动作 40 条/日志 60 行环形缓存、`logs\diag\iom-diag-*.zip` 20MB 上限/7 天清理，无界面按钮仅 AI 排障专用）。同日同版本重打包：AutoFarm 资源阶段末尾自动切换 Auto 炸弹（Bar 用该轮 `best_floor` 推荐炸弹，Vein/Star 用 `Veinmorpher (G)`；只读 Bomb 面板 Stop/Auto 按钮红绿态，不做当前图标识别；不改配置/参数窗/控制通道）。离线回归通过；实机复验观星模式 star 切换通过（2026-12-29 22:42:46 日志切到 `Veinmorpher (G)` 后正常进入下一脚本），Bar/Vein 路径待实际轮次验证。同日同版本重打包：`logs\config-backup\` 增加自动清理（只保留最近 5 份）。同日同版本修订：移除 AI 诊断包导出（`--ctl export-diag`）与 `logs\diag\`，保留现场三件套，排查直接看 `logs\` 下标文件。同日同版本重打包：AutoFarm 无人机预设 Star / Vein 的 Chain Bomber Suit 替换为 Bomb Bear Suit（Bar 不变）；实机已复验观星模式 Star 模板切换（2026-12-30 09:04:21 日志切换为 Bomb Bear、Midas、Starburst、Elixir、Minotaur）。同日同版本重打包：移除 AutoFarm 的 Contract 自动购买功能；Contracts 升级项以后由用户手动操作；AutoFarm 参数窗当前记录只保留雕像达标记录；离线回归通过，实机待复验。同日同版本重打包：AutoFarm 观星模式改为 Currencies Stars 阈值选星——`game_json.py` 补全游戏真实 20 档单位后缀（`k..nvdc`，修正 `qadc/nvdc`、兼容旧别名）并支持 Standard / Scientific / Engineering / No 4 种记法、逗号与额外位数小数；AutoFarm 参数窗与 `--ctl scripts set AutoFarm` 新增「观星达标阈值」（数值 0.01–999.99 两位小数 + 20 档单位，默认 `1.00 t`）；观星每轮先读 Currencies Stars 23 行（含 3 颗未解锁空白占位）选第一颗低于阈值的已解锁星，全部达标写日志并关闭开关，目标星只做关闭隐藏满级 → 按名双向定位 → 跟随 + Wish → 星卡无人机/`Veinmorpher (G)`，红底也不再点购买升级；Currencies 数字 OCR 改 2x 优先、失败回退 3x；私有 UI 元素表补全 4 种计数方式、Extra Notation digits 与 20 档单位倍率；离线纯逻辑、实机历史截图 OCR、参数窗渲染与 Ruff 通过，新观星流程实机待复验。同日（2026-12-30）同版本重打包：AutoFarm 参数窗按三模式显示专属设置（雕像：只缺钻石切黑洞/观星 + 实时雕像进度卡；观星：刷取资源/升级星星子模式；黑洞：自动/手动 Feed + Star→Vein/Vein→Star 补齐顺序），4 个枚举字段接入配置校验/参数窗/`--ctl`；观星刷取资源按最后有值行动态识别解锁星数（不再写死前 20 颗），雕像等待钻石临时切观星时强制只刷资源不买星；旧 `statue_wait` 按当前 Game JSON 校验后忽略；离线 82 项与离屏渲染通过，已重打包并拉起新实例运行，新增分支实机点击待复验。同日同版本重打包：AutoFarm 参数窗统一骨架并修复切换模式窗口高度被拉大——三模式统一固定 580×407 外框，去掉动态 `adjustSize()`，顶部共用运行模式 + 固定两行专属设置 + 固定底部说明区；雕像进度并入第二行，观星升级星星补只读「升级方式」，切换模式/子模式不再改变窗口尺寸；离线回归 87 项、Ruff `F,E9`、schema/registry 与 6 状态离屏渲染通过；同版本重打包 `IOM-BOT.exe`（`APP_VERSION` 保持 `1.05`，SHA256 `889D71ED37F76D874C555ED6EAE8D6FFD06117C9B63C1261DCDBF8DB34C2E543`），旧实例经控制通道退出、新实例经 WMI 拉起运行；实机界面切换待用户复验。同日同版本重打包：Event gift 模式取消 5 分钟复查与沉寂时间，改为每段执行间隔只进一次活动页检查并拾取 gift（查完该段空档剩余时间空闲可跑 relics 小工具；前台校验失败 3 秒后本段重试；下一段空档再查）；Event 参数与 `--ctl scripts set Event` 只留「拾取模式」，旧配置 `gift_quiet_minutes` 读取忽略；离线回归 42 项、Ruff 通过；同版本重打包 `IOM-BOT.exe`（`APP_VERSION` 保持 `1.05`，SHA256 `0CC76D5ED18C2568208E4A37B708E3199286D5EF4E79F2CDB7D2A55252E4AF0F`）并拉起新实例运行。；同日同版本重打包：新增工具页小工具「重生」（`tools.rebirth{enabled}`，默认关闭；卡片标题「重生」，副标题/说明与工具页截图一致）：进空档先回主界面校对无人机 5 套（Bomb Bear / Chain Bomber / Elixir / Void / Angler，一致跳过）并确认/打开楼层 Auto；之后每 60 秒一轮：Upgrades Buy All 两轮（4 击）→ 进 Contracts 停 0.5 秒返回 → 主界面 OCR World Quest，出现（世界4）就 底部菜单→Prestige 点两次 重生 → 回主界面；循环到手动关/暂停/出错自动关；空档小结只记「重生 N 次」（0 次也写、没跑过不记，排在 Arcanist→relics→Event 后）；`--ctl tools set rebirth enabled=on/off`；世界4 楼层实机确认过 World Quest 位置（世界1 无）；2026-12-31 实机跑通：无人机 5 套切换、打开楼层 Auto、第 1 轮 Buy All 两轮 + Contracts 未见 World Quest、60 秒后第 2 轮（Auto 已自动推进到世界4）命中 World Quest → Prestige 点两次完成一次重生 → 回主界面，手动关开关后正常退出让出；2026-12-31 同版本重打包修复并增强：Upgrades Buy All 改为两轮逐击确认变色+被吞补点+等升级文字区结算稳定（原固定 4 连点第 3 击被结算吞掉、第 4 击留下橙色待确认后离开被丢弃，每轮实际只成 1 次 Buy All）；空档入口增加确认自动炸弹为转换炸弹（Transmuter Bomb (G)）；Contracts 保证 Buy Max 后不滑动只点当前屏亮红可买升级项（买满自动隐藏继续下一个、点后变暗即停本轮等点数补充）；2026-12-31 同版本重打包修复 Contracts 行变化判定（买满隐藏后下一行上移同 y 仍亮红被误判无变化，改为行列表+被点行签名双判定）；2026-12-31 同版本重打包：重生小工具无人机预设 Angler（钓鱼）改为 Midas（米达斯），工具页卡片说明与截图同步（SHA256 `BCEB9179A1B48509AFCA67A3382CD342E8DDF9A036DACD6F8A6B98FE2D1E7542`），实机待复验
- **v1.04**（2026-12-28）：新增第 11 个脚本 AutoFarm（挂机首位、默认关闭，雕像 / 观星 / 黑洞三模式）：新增 `data\` 三张静态表与纯逻辑 `game_json / best_floor / statues / stargazing`、AutoFarm 识别器与动作流程、统一卡片式 `CardDialog` 参数窗（共 7 个脚本参数窗，新增 AutoFarm 运行模式与当前记录/清除记录）；雕像达标只通知并等待手动 Gild、星卡点击升级等级 +1 无二次确认、黑洞三槽用 Currencies 持有量数值反查且 Feed 二次确认暂只记录候选、Contract 点击即 1x 购买且轮询刷新、切层后游戏自动关闭主界面 Auto（脚本不额外检查/点击）；重出带 v1.04 徽章的四页截图与 `preview.png`；消费型流程（星卡购买、Contract 单次购买、黑洞 Feed 确认弹窗、Game JSON 真实导出、切层/切套装导航顺序）尚未实机验证。
- **v1.03**（2026-12-27）：新增「工具」页（侧栏在脚本配置与设置之间）与第一个小工具「relics刷新」：卡片只有和脚本同款的启用开关 + `Your Average ≥ 1/[分母]` 设置（默认 15000，1–999999，改完即时保存同步引擎），`config.json` 新增 `tools.relics_refresh`（`enabled` / `average_denominator`，旧配置自动补默认）；开关打开后在挂机空档空闲时运行（无启用间隔脚本 / Event gift 沉寂 / 未启用 Event 的空闲；有间隔脚本到期、空档剩余不足 30 秒、暂停或停止时让出），流程为固定坐标零额外等待点击：菜单→Relics→Summary 读 Your Average（OCR）→未达标留在 Relics 页直接 Reroll→200 钻按钮点两次→Open All→轮询 Open All 按钮变暗判开箱结束→再读，直到 `1/N` 的 N ≤ 分母；达标或出错（OCR 连续 3 次读不出 / 开箱超时 120 秒）会强制截图留档并自动关闭开关写回配置；重出四页截图（版本徽章 v1.03，含工具页）。同日内部收敛与脚本元数据注册表：Event 模式/炸弹坐标/Essence 名单单一来源，10 个脚本的分支、说明、徽章、参数窗、模板要求、截图排除前缀与默认配置统一由 `iom_bs\script_registry.py` 派生（无界面与行为变化）。同日同版本重打包：Drone 燃料时间改为纯 RapidOCR（删除 `templates\digits`）；Lootbug 计数改为 RapidOCR 主用、`LootbugCounterDigits` 0~9 字模兜底（回退与不一致记日志）。
- **v1.02**（2026-12-26）：新增界面暂停超时提醒与自动继续：界面手动暂停满 10 分钟托盘气泡提醒 1 次，满 20 分钟再提醒「10 秒后自动继续」并在 10 秒后自动继续（期间点继续/停止即取消）；`config.json` 新增 `pause_remind_minutes` / `pause_resume_minutes`（默认 10/10，0 = 关闭对应行为，上限 1440，改完重启生效）；`--ctl pause` 记为 AI 控制暂停（`source="ctl"`），不参与提醒/自动继续；托盘气泡点击可唤出主窗口。同步文档、Obsidian 副本并重出三页截图（版本徽章 v1.02）。2026-12-27 新增 Card 10/10 自动合成：Card 清理完本次提示框后自动进 Cards 页定位并合成本次出现的 10/10 卡牌，等自然动画结束后点屏继续并复核成品；不改脚本界面、不加配置开关。
- **v1.01**（2026-12-25）：新增 Codes 自动兑换脚本（第 10 个脚本、间隔脚本第 4 个）：默认每 6 小时（⚙ 1–24 小时可调，重启按状态文件续期）读取 Wiki Codes 页 Reward Codes，首次启用全量试兑且只兑 Reward Codes 表；状态存 `logs\codes-state.json`，失败分支强制截图、日志以 `Codes ` 开头。依赖新增 `curl_cffi`，界面新增 Codes 脚本行与间隔参数窗（模板就绪 10/10），同步文档与三页截图。同日同版本重打包：已兑随机梗句归类（`Yes, you enter codes here`、`Nice try ;)`、`-1,000 runecrafting xp`）补入 `already`，首轮 3 条已兑码状态修正为 `already`；UI 元素表同步 Arcanist Altars `Drift` 解锁与 `Unlock Echo Altar` 解锁区。同日同版本重打包：修复历史日志脚本筛选（历史条目按行首前缀重建归属，引擎 `_item_tag` 与历史解析共用 `logbus.item_from_text`），并移除脚本筛选的「通用」选项。同日同版本重打包：日志页改按视图宽度自动换行并悬挂缩进（续行对齐时间戳右侧正文），视图由 `QPlainTextEdit` 换为 `QTextEdit`，修正时间戳正则恢复时间戳淡灰与行首脚本名粗体着色。
- **v1.00**（2026-12-25）：IOM-BOT 全量重构落地（M0–M6）：PySide6 方案 B 界面、分层架构（contracts / infra / engine / ui）、调度与 9 脚本流程迁移、本地 git 发版、文档重写。同日 UI 视觉补强（同版本重打包）：副标题、彩色 chip、日志行号与脚本名粗体、状态胶囊/统计胶囊、侧栏图标与脚本徽标、卡片轻阴影，重出三页截图。同日根目录轻瘦身（同版本重打包）：打包入口移至 `tools\pack_entry.py`、图标移至 `iom_bs\assets\app.ico`、清理 `.ruff_cache\`。同日筛选框等下拉框箭头改版（同版本重打包）：去掉系统下拉方框，改用 `iom_bs\assets\chevron_down.svg` 细线圆角箭头。同日底部按钮对齐旧版（同版本重打包）：运行/暂停/正在停止时隐藏灰色「开始」，底部固定为主按钮（开始/暂停/继续）+ 停止两个按钮。同日 Bomb 参数窗改回旧版双栏操作（同版本重打包）：左栏 13 种炸弹点一下加入，右栏拖动排序 + 逐条删除，底部保留「共 N 发 / 清空列表 / 取消 / 保存」。同日 Bomb 拖动柄改为 `⠿`（与脚本配置页同款，同版本重打包）。同日脚本配置页拖动排序增加占位提示（同版本重打包）：虚线占位框 + 鼠标旁胶囊 + 底部实时位次提示。同日模板核对口径修正（同版本重打包）：`Store`、`Lootbug` 列入无需入口模板，模板就绪由 7/9 改为 9/9。同日侧栏与底部布局改版（同版本重打包）：侧栏改浅樱粉并通到窗口底部，底部状态条右移到主内容区下方；移除侧栏左下 ADB 卡片（ADB 连接与模板信息统一在脚本配置页右栏查看）。
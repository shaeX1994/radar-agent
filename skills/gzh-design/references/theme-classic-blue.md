# 公众号排版组件库 —— 经典蓝

> **使用说明**：本组件库为「经典蓝（classic-blue）」主题，所有组件使用**内联样式**，可直接复制粘贴到微信公众号编辑器。
>
> **设计风格**：经典蓝 `#0F4C81` + 纯白 + 衬线正文。正文 16px / 行高 1.75 / 段间距 1em / 字间距 0.3px，标题用左侧 4px 蓝色竖条 + 小号章节编号；强调只用主题色加粗与浅蓝底高亮；引用块背景跟随主题色；代码块用 macOS 三色点窗口条。整体是"能安静读完一篇长文"的经典编辑风。
>
> **本主题由 `scripts/gzh_render.py` 确定性实现**（样式令牌在 `config/wechat-style.json`）。改这里必须同步改渲染器，或只改渲染器；两者以 `config/wechat-style.json` 的色值为准。
>
> **公众号平台限制须知**：
> - ❌ 不支持 `<style>`/`<script>`、CSS class/id/`<div>`、`position:fixed/absolute/sticky`、`float`、`@media`/`@keyframes`、`display:grid`、CSS 变量 `var(--x)`
> - ✅ 支持内联 `style`、`display:flex`（有限）、`border-radius`、`box-shadow`、`<section>/<p>/<span>/<strong>/<img>/<h3>`
> - font-size ≤ 24px；正文强调用左竖条/主题色加粗/浅底高亮，**不用四周虚线框**（dashed）
>
> **WeChat 兼容铁律**：
> - 所有"装饰性空元素"（mac 三色点、分割线）内部放 `<span leaf=""><br></span>` 占位，否则微信会剥掉样式
> - 不要把 `font-size` 打在 `<strong>` 上，也不要在同一个 `<p>` 里混多个不同 `font-size`
> - 渐变一律不用：高亮、引用、金句全部用纯色

---

## 设计变量速查表

```
主色（经典蓝）：   #0F4C81（章节编号 / 左侧竖条 / 加粗强调 / 金句）
主色浅底：         #F1F6FB（引用块 / 金句卡 / 尾部 CTA）
主色浅线：         #D6E3F0（次级标题竖条 / 浅分隔）
标题色：           #1F2937
正文色：           #3A3A3A
辅助文字色：       #8A8F99（来源 / 图注 / 说明）
分割线色：         #E5E7EB
代码底：           #F7F8FA；代码窗口条 #EEF0F3；代码字 #383A42
链接色（微信蓝）： #576B95
高亮底色：         #DCE9F6（文字色 #0F4C81）
正文字号：         16px
行高：             1.75
段间距：           1em（16px）
字间距：           0.3px
最大宽度：         677px
内容区边距：       0 10px
```

字体栈：

- 正文（衬线）：`Georgia,'Times New Roman','Songti SC','Noto Serif CJK SC','Source Han Serif SC','SimSun',serif`
- 代码（等宽）：`'SF Mono',Consolas,Menlo,'Courier New',monospace`

---

## 组件 1 全局容器

```html
<section style="max-width:677px;margin:0 auto;padding:0 10px;background:#FFFFFF;font-family:Georgia,'Times New Roman','Songti SC','Noto Serif CJK SC','Source Han Serif SC','SimSun',serif;font-size:16px;line-height:1.75;color:#3A3A3A;letter-spacing:0.3px;overflow-x:hidden;">

  <!-- 所有组件放在这里 -->

</section>
```

---

## 组件 2 章节标题（编号 + 左竖条）

> 编号 `01/02/03…`；末章为结语/总结类时用 `∞`。编号与标题必须分两个 `<p>`，不要塞进同一段。

```html
<section style="margin:40px 0 18px;">
  <p style="margin:0 0 7px;font-size:12px;line-height:1;color:#0F4C81;letter-spacing:2px;font-weight:600;">
    <span leaf="">01</span>
  </p>
  <h3 style="margin:0;padding-left:10px;border-left:4px solid #0F4C81;font-size:19px;line-height:1.45;font-weight:700;color:#1F2937;">
    <span leaf="">章节标题</span>
  </h3>
</section>
```

## 组件 3 次级标题（无编号）

```html
<section style="margin:26px 0 12px;">
  <p style="margin:0;padding-left:10px;border-left:3px solid #D6E3F0;font-size:17px;line-height:1.5;font-weight:700;color:#0F4C81;">
    <span leaf="">小节标题</span>
  </p>
</section>
```

## 组件 4 正文段落

```html
<p style="margin:0 0 16px;font-size:16px;line-height:1.75;color:#3A3A3A;letter-spacing:0.3px;">
  <span leaf="">正文。一段 1–4 句，不超过 120 字。</span>
</p>
```

## 组件 5 行内强调

```html
<!-- 主题色加粗：结论 / 关键数字 / 反常识 -->
<span style="color:#0F4C81;font-weight:700;"><span leaf="">关键结论</span></span>

<!-- 浅底高亮：全文最关键的一句判断，≤2 处 -->
<span style="background:#DCE9F6;color:#0F4C81;font-weight:600;padding:2px 5px;border-radius:3px;"><span leaf="">最关键的一句</span></span>

<!-- 行内代码 -->
<span style="font-family:'SF Mono',Consolas,Menlo,'Courier New',monospace;background:#F7F8FA;color:#383A42;padding:1px 5px;border-radius:3px;"><span leaf="">compaction</span></span>

<!-- 链接（正文不写外链；仅内部/短链用） -->
<span style="color:#576B95;border-bottom:1px solid #576B95;"><span leaf="">链接文字</span></span>
```

## 组件 6 金句卡（整段只有加粗时）

```html
<section style="margin:30px 0;padding:20px 18px;background:#F1F6FB;border-left:4px solid #0F4C81;">
  <p style="margin:0;font-size:17px;line-height:1.8;font-weight:700;color:#0F4C81;">
    <span leaf="">一句能被读者原样转述的判断。</span>
  </p>
</section>
```

## 组件 7 引用块（背景跟随主题）

> 正文尽量不用；文末 CTA 与作者引用例外。

```html
<section style="margin:24px 0;padding:14px 16px;background:#F1F6FB;border-left:4px solid #0F4C81;">
  <p style="margin:0;font-size:14px;line-height:1.75;color:#3A3A3A;">
    <span leaf="">引用内容。</span>
  </p>
</section>
```

## 组件 8 有序 / 无序列表

```html
<section style="margin:0 0 16px;padding-left:2px;">
  <p style="margin:0 0 9px;font-size:16px;line-height:1.75;color:#3A3A3A;letter-spacing:0.3px;">
    <span style="color:#0F4C81;font-weight:700;"><span leaf="">01</span></span>
    <span leaf="">　列表项内容</span>
  </p>
</section>
```

## 组件 9 代码块（mac 样式）

```html
<section style="margin:24px 0;background:#F7F8FA;border:1px solid #E5E7EB;border-radius:8px;overflow:hidden;">
  <section style="padding:9px 12px;background:#EEF0F3;border-bottom:1px solid #E5E7EB;">
    <span style="display:inline-block;width:9px;height:9px;border-radius:50%;background:#FF5F56;margin-right:5px;"><span leaf=""><br></span></span>
    <span style="display:inline-block;width:9px;height:9px;border-radius:50%;background:#FFBD2E;margin-right:5px;"><span leaf=""><br></span></span>
    <span style="display:inline-block;width:9px;height:9px;border-radius:50%;background:#27C93F;margin-right:5px;"><span leaf=""><br></span></span>
    <span style="font-size:11px;color:#8A8F99;letter-spacing:1px;"><span leaf="">bash</span></span>
  </section>
  <section style="padding:12px 14px;">
    <p style="margin:0;font-size:13px;line-height:1.6;font-family:'SF Mono',Consolas,Menlo,'Courier New',monospace;color:#383A42;white-space:normal;"><span leaf="">echo hello</span></p>
  </section>
</section>
```

> 代码块每行一个 `<p style="margin:0">`，**不要用 `white-space:pre`**。

## 组件 10 分割线

```html
<p style="margin:30px 0;text-align:center;font-size:12px;letter-spacing:6px;color:#E5E7EB;">
  <span leaf="">· · ·</span>
</p>
```

## 组件 11 图片来源区

```html
<section style="margin:36px 0 0;padding-top:16px;border-top:1px solid #E5E7EB;">
  <p style="margin:0 0 10px;font-size:12px;letter-spacing:2px;color:#8A8F99;font-weight:600;">
    <span leaf="">来源</span>
  </p>
  <p style="margin:0 0 7px;font-size:13px;line-height:1.7;color:#8A8F99;">
    <span leaf="">1. Anthropic Engineering · 2026-11-06 · The components of agent memory</span>
  </p>
</section>
```

> 公众号正文不能带可点击外链。主来源写进 `content_source_url`（"阅读原文"），这里只列 机构 · 日期 · 标题。

## 组件 12 尾部 CTA（每篇固定，仅末尾一处）

```html
<p style="margin:30px 0;text-align:center;font-size:12px;letter-spacing:6px;color:#E5E7EB;"><span leaf="">· · ·</span></p>
<section style="margin:0 0 8px;padding:20px 18px;background:#F1F6FB;border-left:4px solid #0F4C81;">
  <p style="margin:0 0 6px;font-size:15px;line-height:1.75;color:#3A3A3A;">
    <span style="color:#0F4C81;font-weight:700;"><span leaf="">持续记录 AI 在真实业务场景中的落地可能。</span></span>
  </p>
  <p style="margin:0 0 6px;font-size:15px;line-height:1.75;color:#3A3A3A;">
    <span leaf="">分享一手信息的整理与思考，从具体需求出发，调研海内外AI工具生态</span>
  </p>
  <p style="margin:10px 0 6px;font-size:15px;line-height:1.75;color:#3A3A3A;">
    <span leaf="">觉得内容有帮助，欢迎点击上方蓝字</span>
    <span style="color:#0F4C81;font-weight:700;"><span leaf="">关注</span></span>
    <span leaf="">本号，或</span>
    <span style="color:#0F4C81;font-weight:700;"><span leaf="">转发</span></span>
    <span leaf="">给同样在关注 AI 落地的朋友。</span>
  </p>
</section>
```

---

## 完整文章模板骨架

```
全局容器（组件 1）
├─ 正文段落（组件 4，可含组件 5 行内强调）
├─ 章节标题（组件 2 / 3）+ 段落 …
├─ 金句卡（组件 6，0–3 处）
├─ 代码块（组件 9）/ 列表（组件 8）/ 分割线（组件 10，可选）
├─ 来源区（组件 11，始终倒数第二）
└─ 尾部 CTA（组件 12，始终最后）
```

## 文章类型 → 组件组合配方

| 文章类型 | 核心组合 | 点缀 | 说明 |
|---|---|---|---|
| 观点 / 深度分析 | 2 + 4 + 6 | 10 | 金句卡 1–2 处，不堆编号小节以外的小标题 |
| 机制解释 / 技术拆解 | 2 + 3 + 4 + 9 | 8 + 10 | 分层用次级标题，命令/提示词进代码块 |
| 落地判断 / 清单 | 2 + 8 + 4 | 6 | 列表项带 01/02 编号，一条一个判断 |
| 数据 / 测评定论 | 2 + 4 + 6 | 8 | 数字进正文加粗，不堆表格 |

## Markdown → 组件映射表

| Markdown | 组件 |
|---|---|
| `# 标题` | 不进正文（公众号标题由发布接口写入） |
| `## / ###` | 组件 2（编号章节）/ 组件 3（次级标题） |
| 段落 | 组件 4 |
| `**文字**` | 组件 5 主题色加粗 |
| `==文字==` | 组件 5 浅底高亮 |
| 整段只有 `**…**` | 组件 6 金句卡 |
| `` `code` `` | 组件 5 行内代码 |
| ` ``` ` | 组件 9 mac 代码块 |
| `- / 1.` | 组件 8 |
| `> 引用` | 组件 7（正文不推荐） |
| `---` | 组件 10 |
| `## 来源` | 组件 11 |
| 文末 | 组件 12（渲染器固定注入，Markdown 里不写） |

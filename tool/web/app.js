"use strict";
const byId = id => document.getElementById(id);
let token = "", session = "", model = null, busy = false;
const notice = text => { byId("notice").textContent = text; };

function add(parent, tag, text, className) {
  const element = document.createElement(tag);
  element.textContent = text;
  if (className) element.className = className;
  parent.append(element);
  return element;
}

async function request(path, body) {
  const response = await fetch(path, body ? {method: "POST", headers: {
    "Content-Type": "application/json", "X-AT-Session": token
  }, body: JSON.stringify(body)} : {});
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || "请求失败");
  return data;
}

async function action(work) {
  if (busy) return;
  busy = true;
  byId("send").disabled = true;
  byId("scan").disabled = true;
  notice("");
  try { await work(); } catch (error) { notice(error.message); }
  finally {
    busy = false;
    byId("send").disabled = !token;
    byId("scan").disabled = false;
  }
}

function autoPort() {
  return byId("port").dataset.auto || "";
}

function showConnection() {
  const port = byId("port").value || autoPort();
  const baud = byId("baud").value;
  byId("connection").textContent = port ? port + " · " + baud + " baud" : "请选择 AT 串口";
}

async function scan() {
  const config = await request("/api/status");
  token = config.token;
  model = config.model;
  byId("model").textContent = model
    ? "发送时将问题与脱敏的诊断摘要交给 " + model + " 分析。"
    : "当前使用本机知识库解读。配置模型后即可在聊天中获得模型分析。";
  const select = byId("port");
  const selected = select.value;
  select.replaceChildren(new Option("自动识别 AT 串口", ""));
  for (const item of config.ports) select.add(new Option(item.port + " · " + item.description, item.port));
  if (config.ports.some(item => item.port === selected)) select.value = selected;
  const candidates = config.ports.filter(item => /\bAT\s+Port\b|AT\s*串口/i.test(item.description));
  select.dataset.auto = candidates.length === 1 ? candidates[0].port : "";
  showConnection();
  if (!config.ports.length) notice("未发现串口。请连接开发板并刷新。");
}

function showTrace(parent, report) {
  const heading = add(parent, "h3", "排查过程");
  heading.title = report.title;
  for (const item of report.steps) {
    const entry = add(parent, "details", "", "trace");
    entry.open = true;
    add(entry, "summary", item.step + (item.purpose ? " · " + item.purpose : ""));
    if (item.sent) {
      const code = add(entry, "pre", "> " + item.sent + "\n" +
        item.replies.map(line => "< " + line).join("\n"));
      code.setAttribute("aria-label", "发出的指令和脱敏回包");
    } else {
      add(entry, "p", item.observed);
    }
    const details = add(entry, "dl", "");
    for (const [label, value] of [["判断", item.assessment], ["下一步", item.next_check]]) {
      if (!value) continue;
      add(details, "dt", label);
      add(details, "dd", value);
    }
    if (item.reference?.pdf_page) {
      const ref = item.reference;
      add(entry, "p", [ref.source?.split("/").at(-1), "V" + ref.version,
        "PDF 第 " + ref.pdf_page + " 页"].filter(Boolean).join(" · "), "meta");
    }
  }
  for (const item of report.cases || []) {
    const entry = add(parent, "details", "", "trace");
    add(entry, "summary", "参考案例 · " + item.title);
    add(entry, "p", item.scope + " · " + item.finding);
    const url = new URL(item.url);
    if (url.protocol === "https:") {
      const source = add(entry, "a", "查看案例来源");
      source.href = url.href;
      source.target = "_blank";
      source.rel = "noopener noreferrer";
    }
  }
}

byId("scan").addEventListener("click", () => action(scan));
byId("port").addEventListener("change", showConnection);
byId("baud").addEventListener("input", showConnection);
byId("example")?.addEventListener("click", () => {
  byId("question").value = byId("example").textContent;
  byId("question").focus();
});
byId("question").addEventListener("keydown", event => {
  if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
    event.preventDefault();
    if (!busy && token) byId("ask").requestSubmit();
  }
});
byId("ask").addEventListener("submit", event => {
  event.preventDefault();
  action(async () => {
    const question = byId("question").value.trim();
    if (!question) return;
    if (!session && !byId("port").value && !autoPort()) {
      byId("settings").open = true;
      byId("port").focus();
      notice("请选择已确认的 AT 串口，再发送。");
      return;
    }
    const chat = byId("chat");
    chat.querySelector(".intro")?.remove();
    add(chat, "div", question, "message user");
    const reply = add(chat, "article", "", "message");
    reply.setAttribute("aria-label", "排障回复");
    const progress = add(reply, "p", "正在检查…", "meta");
    byId("question").value = "";
    try {
      const result = await request("/api/ask", {
        question, session, port: byId("port").value,
        baud: Number(byId("baud").value)
      });
      session = result.session;
      progress.remove();
      add(reply, "p", result.summary, "summary");
      if (result.report) showTrace(reply, result.report);
      if (model) {
        const analysisStatus = add(reply, "p", "正在分析已取得的证据…", "meta");
        try {
          const analysis = await request("/api/chat", {session, question});
          analysisStatus.remove();
          add(reply, "h3", "模型解读");
          add(reply, "p", analysis.text, "analysis");
        } catch (error) {
          analysisStatus.textContent = "模型分析未完成：" + error.message;
        }
      }
    } catch (error) {
      progress.textContent = error.message;
      byId("question").value = question;
      if (error.message.includes("串口")) byId("settings").open = true;
    }
    reply.scrollIntoView({block: "start", behavior: "smooth"});
  });
});
action(scan);

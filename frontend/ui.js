const form = document.querySelector("form");
const files = document.querySelector("#files");
const question = document.querySelector("#question");
const button = form.querySelector("button");
const statusLine = document.querySelector("#status");
const promptLabel = document.querySelector("#prompt");
let socket;
let article;

function append(parent, tag, value) {
  const node = document.createElement(tag);
  node.textContent = value;
  parent.append(node);
  return node;
}

files.onchange = () => {
  const list = document.querySelector("#sources");
  list.replaceChildren();
  for (const file of files.files) {
    const row = append(list, "li", "");
    append(row, "strong", file.name);
    append(row, "small", Math.max(1, Math.ceil(file.size / 1024)) + " KiB");
  }
};

question.onkeydown = event => {
  if ((event.ctrlKey || event.metaKey) && event.key === "Enter" && !button.disabled) {
    event.preventDefault();
    form.requestSubmit();
  }
};

function showResult(result) {
  append(article, "p", result.final_answer);
  if (result.generated_sql) {
    const details = append(article, "details", "");
    append(details, "summary", "SQL used");
    append(details, "pre", result.generated_sql);
    const copy = append(details, "button", "Copy SQL");
    copy.onclick = async () => {
      try {
        await navigator.clipboard.writeText(result.generated_sql);
        copy.textContent = "Copied";
      } catch {
        copy.textContent = "Select SQL above to copy";
      }
    };
  }
  if (result.result_columns?.length) {
    const table = append(article, "table", "");
    const header = table.insertRow();
    result.result_columns.forEach(col => append(header, "th", col));
    for (const values of result.result_rows || []) {
      const row = table.insertRow();
      values.forEach(value => append(row, "td", value ?? "NULL"));
    }
  }
  const chart = result.chart_spec;
  if (chart) {
    const type = chart.type === "bar" ? "bar" : "scatter";
    Plotly.newPlot(append(article, "div", ""), [{
      type, mode: chart.type === "line" ? "lines+markers" : "markers", x: chart.x, y: chart.y
    }], {xaxis: {title: {text: chart.x_label}}, yaxis: {title: {text: chart.y_label}}}, {responsive: true});
  }
}

form.onsubmit = event => {
  event.preventDefault();
  const message = question.value.trim();
  if (!message) return;
  const selected = Array.from(files.files);
  if (selected.length > 10 || selected.reduce((n, file) => n + file.size, 0) > 10 * 1024 ** 2) {
    statusLine.textContent = "Choose up to 10 CSV files totaling 10 MiB or less.";
    return;
  }
  button.disabled = true;
  files.disabled = true;
  question.value = "";
  statusLine.classList.add("busy");
  statusLine.textContent = socket ? "Sending clarification…" : "Connecting…";
  if (socket) {
    append(article, "p", message);
    socket.send(message);
    return;
  }
  document.querySelector("#activity").hidden = false;
  document.querySelector("#steps").replaceChildren();
  article = document.createElement("article");
  document.querySelector("#history").prepend(article);
  append(article, "h2", message);
  const protocol = location.protocol === "https:" ? "wss:" : "ws:";
  socket = new WebSocket(protocol + "//" + location.host + "/ask");
  socket.onopen = () => {
    socket.send(JSON.stringify({question: message, files: selected.map(file => file.name)}));
    statusLine.textContent = "Uploading CSV files…";
    selected.forEach(file => socket.send(file));
  };
  socket.onmessage = event => {
    const result = JSON.parse(event.data);
    if (result.progress) {
      append(document.querySelector("#steps"), "li", result.progress);
      statusLine.textContent = result.progress + "…";
      return;
    }
    statusLine.classList.remove("busy");
    if (result.clarification) {
      append(article, "p", result.clarification);
      promptLabel.textContent = "Clarification";
      statusLine.textContent = result.clarification;
      button.textContent = "Send reply";
      button.disabled = false;
      question.focus();
    } else {
      showResult(result);
      statusLine.textContent = "Answer ready.";
    }
  };
  socket.onclose = event => {
    const lastStage = statusLine.textContent.replace(/…$/, "");
    statusLine.classList.remove("busy");
    if (event.code !== 1000) {
      statusLine.textContent = event.reason || `Connection closed during “${lastStage}”. You can retry this question.`;
      append(article, "p", statusLine.textContent);
      if (!question.value) question.value = message;
    }
    socket = null;
    files.disabled = false;
    button.disabled = false;
    promptLabel.textContent = "Question";
    button.textContent = "Run query";
  };
};

/* Markdown stays untrusted; only sanitized markup reaches the message DOM. */
(() => {
  "use strict";
  const escape = value => String(value).replace(/[&<>"']/g, char => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[char]));
  const sourceHTML = new WeakMap();
  const codeSources = new WeakMap();
  const markdown = new marked.Marked({gfm:true, breaks:true});
  const mathToken = (raw, text, display) => ({type:display ? "chatBlockMath" : "chatInlineMath", raw, text, display});
  const mathHTML = token => `<span class="chat-math" data-tex="${escape(token.text)}" data-display="${token.display}">${escape(token.raw)}</span>`;
  markdown.use({
    renderer: {
      html: token => escape(token.text),
      image: token => escape(token.text || "图片"),
      code: token => `<pre><code data-language="${escape((token.lang || "").split(/\s/)[0].slice(0,32))}">${escape(token.text)}</code></pre>`,
    },
    extensions: [
      {
        name:"chatBlockMath", level:"block",
        start: text => text.search(/(?:^|\n) {0,3}(?:\$\$|\\\[|\\begin\{(?:align\*?|equation\*?|gather\*?)\})/),
        tokenizer(text) {
          const match = /^(?: {0,3}\$\$([\s\S]+?)\$\$| {0,3}\\\[([\s\S]+?)\\\])(?:[ \t]*\n|$)/.exec(text);
          if (match) return mathToken(match[0], (match[1] ?? match[2]).trim(), true);
          const environment = /^ {0,3}(\\begin\{(align\*?|equation\*?|gather\*?)\}[\s\S]+?\\end\{\2\})(?:[ \t]*\n|$)/.exec(text);
          if (environment) return mathToken(environment[0], environment[1], true);
        },
        renderer: token => `<div class="chat-math-block">${mathHTML(token)}</div>`,
      },
      {
        name:"chatInlineMath", level:"inline",
        start: text => text.search(/\$|\\[([]/),
        tokenizer(text) {
          const match = /^(?:\$\$([\s\S]+?)\$\$|\\\[([\s\S]+?)\\\]|\\\(([\s\S]+?)\\\)|\$(?!\s|\$)((?:\\.|[^\\$\n])+?)(?<!\s)\$(?!\d))/.exec(text);
          if (match) return {...mathToken(match[0], match[1] ?? match[2] ?? match[3] ?? match[4], false), display:match[1] !== undefined || match[2] !== undefined};
        },
        renderer: mathHTML,
      },
      {
        // Models often emit **标题 **, which CommonMark treats as literal stars.
        name:"chatLooseStrong", level:"inline", start:text => text.indexOf("**"),
        tokenizer(text) {
          const match = /^\*\*([^*\n]+?)\*\*/.exec(text);
          if (match && match[1].trim() && match[1] !== match[1].trim()) {
            return {type:"chatLooseStrong", raw:match[0], tokens:this.lexer.inlineTokens(match[1].trim())};
          }
        },
        renderer(token) { return `<strong>${this.parser.parseInline(token.tokens)}</strong>`; },
      },
    ],
  });

  function renderCode(code) {
    const text = code.textContent;
    const language = code.dataset.language || "";
    code.className = "hljs";
    if (language && hljs.getLanguage(language)) {
      code.innerHTML = hljs.highlight(text, {language, ignoreIllegals:true}).value;
    }
    return language;
  }

  function codeBlock(pre, existing) {
    const incoming = pre.querySelector("code");
    if (!incoming) return pre;
    const text = incoming.textContent;
    const language = incoming.dataset.language || "";
    let block = existing?.classList?.contains("chat-code") ? existing : null;
    if (!block) {
      block = document.createElement("section");
      block.className = "chat-code";
      const toolbar = document.createElement("div");
      toolbar.className = "chat-code-toolbar";
      const label = document.createElement("span");
      label.className = "chat-code-language";
      const copy = document.createElement("button");
      copy.type = "button";
      copy.className = "chat-code-copy";
      copy.textContent = "复制代码";
      copy.setAttribute("aria-label", "复制代码");
      toolbar.append(label, copy);
      block.append(toolbar, pre);
    }
    const code = block.querySelector("pre code");
    if (code.textContent !== text || code.dataset.language !== language || !code.classList.contains("hljs")) {
      code.textContent = text;
      code.dataset.language = language;
      renderCode(code);
    }
    block.querySelector(".chat-code-language").textContent = language || "纯文本";
    codeSources.set(block, text);
    return block;
  }

  async function copyCode(event) {
    const button = event.target.closest(".chat-code-copy");
    if (!button) return;
    const text = codeSources.get(button.closest(".chat-code")) || "";
    try {
      if (navigator.clipboard?.writeText) await navigator.clipboard.writeText(text);
      else {
        const field = document.createElement("textarea");
        field.value = text;
        field.style.cssText = "position:fixed;left:-9999px;top:0";
        document.body.append(field);
        field.select();
        try { if (!document.execCommand("copy")) throw new Error("copy failed"); }
        finally { field.remove(); button.focus({preventScroll:true}); }
      }
      button.textContent = "已复制";
    } catch {
      button.textContent = "复制失败，请选择代码复制";
    }
    clearTimeout(button.resetTimer);
    button.resetTimer = setTimeout(() => { button.textContent = "复制代码"; }, 1800);
  }

  function decorate(node) {
    if (node.nodeType !== Node.ELEMENT_NODE) return node;
    if (node.tagName === "PRE") return codeBlock(node);
    for (const pre of node.querySelectorAll("pre")) {
      const marker = document.createTextNode("");
      pre.before(marker);
      marker.replaceWith(codeBlock(pre));
    }
    for (const anchor of node.querySelectorAll("a")) {
      const href = anchor.getAttribute("href");
      let safe = false;
      try {
        const url = new URL(href);
        safe = ["https:", "http:", "mailto:"].includes(url.protocol) && !url.username && !url.password;
      } catch { /* Render unsupported links as ordinary text. */ }
      if (!safe) anchor.removeAttribute("href");
      else { anchor.target = "_blank"; anchor.rel = "noopener noreferrer"; }
    }
    const formulas = [...node.querySelectorAll(".chat-math")];
    if (node.matches(".chat-math")) formulas.unshift(node);
    for (const formula of formulas) {
      try {
        katex.render(formula.dataset.tex || "", formula, {
          displayMode:formula.dataset.display === "true", throwOnError:false,
          trust:false, strict:"ignore", maxExpand:1000, maxSize:20,
        });
      } catch { /* Keep the original formula readable if it cannot be laid out. */ }
    }
    if (node.tagName === "TABLE") {
      const scroll = document.createElement("div");
      scroll.className = "chat-table-scroll";
      scroll.tabIndex = 0;
      scroll.append(node);
      return scroll;
    }
    return node;
  }

  function render(message, text) {
    let content = message.querySelector(":scope > .chat-markdown");
    if (!content) {
      content = document.createElement("div");
      content.className = "chat-markdown";
      content.addEventListener("click", copyCode);
      message.replaceChildren(content);
      message.classList.add("chat-rich");
    }
    if (content.chatSource === text) return;
    const fragment = DOMPurify.sanitize(markdown.parse(String(text || "")), {
      RETURN_DOM_FRAGMENT:true,
      ALLOWED_TAGS:["p","br","strong","em","del","s","h1","h2","h3","h4","h5","h6","hr",
        "ul","ol","li","blockquote","pre","code","a","table","thead","tbody","tr","th","td","span","div"],
      ALLOWED_ATTR:["href","title","class","start","align","data-language","data-tex","data-display"],
      ALLOW_DATA_ATTR:false,
    });
    const previous = [...content.childNodes];
    const next = [...fragment.childNodes].map((node,index) => {
      const raw = node.nodeType === Node.ELEMENT_NODE ? node.outerHTML : node.textContent;
      if (sourceHTML.get(previous[index]) === raw) return previous[index];
      const decorated = node.nodeName === "PRE" ? codeBlock(node, previous[index]) : decorate(node);
      sourceHTML.set(decorated, raw);
      return decorated;
    });
    // Keep completed blocks, code toolbars and their horizontal scroll position.
    // Moving existing nodes also retains the user's selection in older blocks.
    for (let index=0; index<next.length; index++) {
      if (content.childNodes[index] !== next[index]) content.insertBefore(next[index], content.childNodes[index] || null);
    }
    while (content.childNodes.length > next.length) content.lastChild.remove();
    content.chatSource = text;
  }

  function createStream(message, {beforeRender=()=>{}, afterRender=()=>{}, visible=()=>message.isConnected} = {}) {
    let target = "", shown = "", frame = null, lastTime = 0, lastPaint = 0, position = 0;
    let stopped = false, ending = false, resolveEnd;
    const reducedMotion = matchMedia("(prefers-reduced-motion: reduce)").matches;
    function paint(text) {
      beforeRender();
      render(message, text);
      afterRender();
      shown = text;
    }
    function settle() {
      message.classList.remove("chat-streaming");
      resolveEnd?.();
      resolveEnd = null;
    }
    function tick(now) {
      frame = null;
      if (stopped) return;
      const elapsed = Math.min((now - (lastTime || now-16)) / 1000, .05);
      lastTime = now;
      if (reducedMotion || document.hidden || !visible()) position = target.length;
      else {
        // Keep a readable typing pace even if the model returns a large burst.
        // Completion drains at the same pace instead of flushing the queue.
        const charactersPerSecond = target.length-position > 1200 ? 48 : 36;
        position = Math.min(target.length, position + charactersPerSecond * elapsed);
      }
      let end = Math.floor(position);
      // Never reveal half a Unicode surrogate pair (emoji, historic scripts).
      if (end && end < target.length && /[\uD800-\uDBFF]/.test(target[end-1])) end--;
      if (end > shown.length && (now-lastPaint >= 16 || end === target.length)) {
        paint(target.slice(0,end));
        lastPaint = now;
      }
      if (shown !== target) frame = requestAnimationFrame(tick);
      else { lastTime = 0; if (ending) settle(); }
    }
    function push(text) {
      if (stopped) return;
      text = String(text || "");
      if (text === target) return;
      if (!text.startsWith(shown)) { shown = ""; position = 0; }
      target = text;
      message.classList.add("chat-streaming");
      if (reducedMotion || document.hidden || !visible()) {
        position = target.length;
        paint(target);
        if (ending) settle();
      } else if (frame === null) frame = requestAnimationFrame(tick);
    }
    function stop(flush = false) {
      if (frame !== null) cancelAnimationFrame(frame);
      frame = null;
      if (flush && target !== shown) paint(target);
      stopped = true;
      settle();
    }
    return {
      push,
      finish(text) {
        if (stopped) return Promise.resolve();
        ending = true;
        const complete = new Promise(resolve => { resolveEnd = resolve; });
        push(text);
        if (document.hidden || !visible() || reducedMotion) {
          if (frame !== null) cancelAnimationFrame(frame);
          frame = null;
          position = target.length;
          if (target !== shown) paint(target);
        }
        if (shown === target) settle();
        return complete;
      },
      stop,
    };
  }
  window.TinyChat = {render, createStream};
})();

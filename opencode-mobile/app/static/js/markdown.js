/* ==========================================================================
   Antigravity Mobile — Lightweight, XSS-Safe Markdown Renderer (Zero Deps)
   ========================================================================== */

(() => {
  "use strict";

  function escapeHtml(str) {
    return String(str || "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function splitTableRow(line) {
    return line
      .trim()
      .replace(/^\|/, "")
      .replace(/\|$/, "")
      .split("|")
      .map((c) => c.trim());
  }

  function renderInline(raw) {
    let s = escapeHtml(raw);

    // Protect inline code spans first so link/emphasis regexes never touch them
    const inlineCodes = [];
    s = s.replace(/`([^`]+)`/g, (_, code) => {
      const idx = inlineCodes.length;
      inlineCodes.push(`<code>${code}</code>`);
      return `\u0000IC_${idx}\u0000`;
    });

    // Render Markdown links (both http(s):// and file://) into placeholders
    const links = [];
    s = s.replace(/\[([^\]]+)\]\(((?:https?:\/\/|file:\/\/)[^\s)]+)\)/g, (_, label, url) => {
      const idx = links.length;
      if (url.startsWith("file://")) {
        const cleanPath = url.replace(/^file:\/\//, "");
        links.push(
          `<button type="button" class="md-file-link" data-file-path="${cleanPath}" title="${cleanPath}">${label}</button>`
        );
      } else {
        links.push(`<a href="${url}" target="_blank" rel="noopener noreferrer">${label}</a>`);
      }
      return `\u0000LK_${idx}\u0000`;
    });

    s = s.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
    s = s.replace(/\*([^*]+)\*/g, "<em>$1</em>");
    s = s.replace(/~~([^~]+)~~/g, "<del>$1</del>");

    s = s.replace(/\u0000LK_(\d+)\u0000/g, (_, i) => links[Number(i)] || "");
    s = s.replace(/\u0000IC_(\d+)\u0000/g, (_, i) => inlineCodes[Number(i)] || "");
    return s;
  }

  function renderMarkdown(md) {
    const codeBlocks = [];
    let text = String(md || "").replace(/```([a-zA-Z0-9_-]*)\n([\s\S]*?)```/g, (_, lang, code) => {
      const idx = codeBlocks.length;
      codeBlocks.push({ lang: lang || "code", code: code.replace(/\n$/, "") });
      return `\u0000CODEBLOCK_${idx}\u0000`;
    });

    const lines = text.split("\n");
    const out = [];
    const listStack = [];

    const popList = () => {
      const top = listStack.pop();
      if (!top) return;
      if (top.liOpen) out.push("</li>");
      out.push(`</${top.tag}>`);
    };

    const closeLists = () => {
      while (listStack.length) popList();
    };

    const pushListItem = (tag, indentStr, content, startNum = 1) => {
      const indent = indentStr.replace(/\t/g, "  ").length;
      while (listStack.length && indent < listStack[listStack.length - 1].indent) {
        popList();
      }
      if (listStack.length) {
        const top = listStack[listStack.length - 1];
        if (indent > top.indent) {
          const openTag = tag === "ol" && startNum > 1 ? `<ol start="${startNum}">` : `<${tag}>`;
          out.push(openTag);
          listStack.push({ tag, indent, liOpen: false });
        } else if (top.tag !== tag) {
          popList();
          const openTag = tag === "ol" && startNum > 1 ? `<ol start="${startNum}">` : `<${tag}>`;
          out.push(openTag);
          listStack.push({ tag, indent, liOpen: false });
        } else if (top.liOpen) {
          out.push("</li>");
          top.liOpen = false;
        }
      } else {
        const openTag = tag === "ol" && startNum > 1 ? `<ol start="${startNum}">` : `<${tag}>`;
        out.push(openTag);
        listStack.push({ tag, indent, liOpen: false });
      }
      out.push(`<li>${renderInline(content)}`);
      listStack[listStack.length - 1].liOpen = true;
    };

    for (let i = 0; i < lines.length; i++) {
      const line = lines[i];

      if (/^\u0000CODEBLOCK_(\d+)\u0000$/.test(line.trim())) {
        closeLists();
        const idx = Number(line.trim().match(/(\d+)/)[1]);
        const blk = codeBlocks[idx];
        out.push(
          `<div class="code-block"><div class="code-header"><span>${escapeHtml(blk.lang)}</span>` +
            `<button type="button" class="copy-code-btn">Copy</button></div>` +
            `<pre><code>${escapeHtml(blk.code)}</code></pre></div>`
        );
        continue;
      }

      if (line.includes("|") && i + 1 < lines.length && /^\s*\|?[\s:-]+\|[\s|:-]*$/.test(lines[i + 1])) {
        closeLists();
        const headerCells = splitTableRow(line);
        i += 1;
        let html = '<div class="md-table-wrap"><table class="md-table"><thead><tr>';
        headerCells.forEach((c) => (html += `<th>${renderInline(c)}</th>`));
        html += "</tr></thead><tbody>";
        while (i + 1 < lines.length && lines[i + 1].includes("|") && lines[i + 1].trim() !== "") {
          i += 1;
          const cells = splitTableRow(lines[i]);
          html += "<tr>";
          cells.forEach((c) => (html += `<td>${renderInline(c)}</td>`));
          html += "</tr>";
        }
        html += "</tbody></table></div>";
        out.push(html);
        continue;
      }

      const heading = line.match(/^(#{1,4})\s+(.*)$/);
      if (heading) {
        closeLists();
        const lvl = heading[1].length;
        out.push(`<h${lvl}>${renderInline(heading[2])}</h${lvl}>`);
        continue;
      }

      const ulMatch = line.match(/^(\s*)[-*+]\s+(.*)$/);
      if (ulMatch) {
        pushListItem("ul", ulMatch[1], ulMatch[2]);
        continue;
      }

      const olMatch = line.match(/^(\s*)(\d+)\.\s+(.*)$/);
      if (olMatch) {
        pushListItem("ol", olMatch[1], olMatch[3], Number(olMatch[2]) || 1);
        continue;
      }

      if (/^\s*([-*_])\1{2,}\s*$/.test(line)) {
        closeLists();
        out.push("<hr>");
        continue;
      }

      const bqMatch = line.match(/^>\s?(.*)$/);
      if (bqMatch) {
        closeLists();
        out.push(`<blockquote>${renderInline(bqMatch[1])}</blockquote>`);
        continue;
      }

      if (line.trim() === "") {
        closeLists();
        continue;
      }

      closeLists();
      out.push(`<p>${renderInline(line)}</p>`);
    }
    closeLists();
    return out.join("");
  }

  // navigator.clipboard needs HTTPS; the textarea fallback also works on plain-HTTP LAN Ingress.
  async function copyText(text) {
    const value = String(text || "");
    if (!value) return false;
    try {
      if (navigator.clipboard && navigator.clipboard.writeText) {
        await navigator.clipboard.writeText(value);
        return true;
      }
    } catch {
      // fall through to execCommand fallback
    }
    try {
      const ta = document.createElement("textarea");
      ta.value = value;
      ta.setAttribute("readonly", "");
      ta.style.position = "fixed";
      ta.style.opacity = "0";
      document.body.appendChild(ta);
      ta.focus();
      ta.select();
      const ok = document.execCommand("copy");
      document.body.removeChild(ta);
      return Boolean(ok);
    } catch {
      return false;
    }
  }

  function wireCopyButtons(root, { showToast, onOpenArtifact } = {}) {
    const toast = typeof showToast === "function" ? showToast : () => {};
    root.querySelectorAll(".copy-code-btn").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const codeEl = btn.closest(".code-block")?.querySelector("code");
        if (!codeEl) return;
        const ok = await copyText(codeEl.textContent || "");
        if (!ok) {
          toast("Copy unavailable");
          return;
        }
        btn.textContent = "Copied";
        setTimeout(() => (btn.textContent = "Copy"), 1500);
      });
    });

    root.querySelectorAll(".md-file-link").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const filePath = btn.getAttribute("data-file-path") || btn.textContent || "";
        const artMatch = filePath.match(
          /\/brain\/([A-Za-z0-9][A-Za-z0-9_-]{1,127})\/((?:scratch\/)?[A-Za-z0-9][A-Za-z0-9._-]{0,199})(?:#.*)?$/
        );
        if (
          typeof onOpenArtifact === "function" &&
          artMatch &&
          !artMatch[2].endsWith(".metadata.json") &&
          !artMatch[2].includes("..")
        ) {
          onOpenArtifact(artMatch[2], artMatch[1]);
          return;
        }
        const ok = await copyText(filePath);
        toast(ok ? "Copied " + filePath : filePath);
      });
    });
  }

  window.AgMarkdown = {
    escapeHtml,
    renderInline,
    renderMarkdown,
    copyText,
    wireCopyButtons,
  };
})();

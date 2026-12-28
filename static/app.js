(() => {
  "use strict";

  const state = {
    documents: [],
    currentView: "dashboard",
    viva: {
      status: "idle", // idle | awaiting_answer | evaluated | summary
      documentId: "",
      documentName: "",
      totalQuestions: 5,
      currentIndex: 0,
      currentQuestion: "",
      currentOptions: [],
      currentCorrectOption: "",
      currentExplanation: "",
      selectedOption: "",
      askedQuestions: [],
      results: [],
    },
  };

  function escapeHtml(value) {
    if (value === null || value === undefined) return "";
    return String(value)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function formatSafeMarkdownText(text) {
    const escaped = escapeHtml(text || "");
    const lines = escaped.split(/\r?\n/);
    const rendered = lines.map((line) => {
      const trimmed = line.trim();
      if (/^#{1,3}\s+/.test(trimmed)) {
        const heading = trimmed.replace(/^#{1,3}\s+/, "");
        return `<h6>${heading.replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>")}</h6>`;
      }
      const withBold = line.replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>");
      return withBold;
    });
    return rendered.join("<br>");
  }

  function formatBytes(bytes) {
    if (!bytes || bytes < 1024) return `${bytes || 0} B`;
    if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
    return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
  }

  function showAlert(message, kind = "error") {
    const banner = document.getElementById("global-alert");
    banner.textContent = message;
    banner.className = `alert-banner mb-3 ${kind === "success" ? "is-success" : "is-error"}`;
    banner.classList.remove("d-none");
  }

  function clearAlert() {
    const banner = document.getElementById("global-alert");
    banner.classList.add("d-none");
    banner.textContent = "";
  }

  function setButtonLoading(button, isLoading, loadingText, idleText) {
    if (!button) return;
    button.disabled = isLoading;
    button.textContent = isLoading ? loadingText : idleText;
  }

  async function apiRequest(url, options = {}) {
    let response;
    try {
      response = await fetch(url, options);
    } catch (_err) {
      throw new Error(
        "Could not reach the backend server. Ensure uvicorn is running and open the app via http://127.0.0.1:8000."
      );
    }
    let data = {};
    try {
      data = await response.json();
    } catch (_err) {
      data = {};
    }
    if (!response.ok) {
      throw new Error(data.error || `Request failed (${response.status}).`);
    }
    return data;
  }

  function switchView(viewName) {
    clearAlert();
    state.currentView = viewName;

    document.querySelectorAll(".view-section").forEach((section) => {
      section.classList.toggle("d-none", section.id !== `view-${viewName}`);
    });

    document.querySelectorAll(".sidebar-nav .nav-link").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.view === viewName);
    });

    const offcanvasEl = document.getElementById("mobileSidebar");
    const offcanvas = bootstrap.Offcanvas.getInstance(offcanvasEl);
    if (offcanvas) {
      offcanvas.hide();
    }
  }

  function renderDocumentsDependentViews() {
    const docs = state.documents;
    const notesCount = docs.filter((d) => d.type === "notes").length;
    const papersCount = docs.filter((d) => d.type === "paper").length;
    const pagesCount = docs.reduce((sum, d) => sum + (Number(d.page_count) || 0), 0);

    document.getElementById("stat-notes").textContent = String(notesCount);
    document.getElementById("stat-papers").textContent = String(papersCount);
    document.getElementById("stat-pages").textContent = String(pagesCount);

    // Dashboard table
    const dashEmpty = document.getElementById("dash-files-empty");
    const dashWrap = document.getElementById("dash-files-wrap");
    const dashBody = document.getElementById("dash-files-body");

    if (docs.length === 0) {
      dashEmpty.classList.remove("d-none");
      dashWrap.classList.add("d-none");
      dashBody.innerHTML = "";
    } else {
      dashEmpty.classList.add("d-none");
      dashWrap.classList.remove("d-none");
      dashBody.innerHTML = docs
        .map(
          (doc) => `
          <tr>
            <td>${escapeHtml(doc.filename)}</td>
            <td><span class="badge-tag">${doc.type === "paper" ? "Paper" : "Notes"}</span></td>
            <td>${escapeHtml(doc.page_count)}</td>
            <td>${escapeHtml(doc.chunk_count)}</td>
          </tr>
        `
        )
        .join("");
    }

    // Documents table
    const docsEmpty = document.getElementById("docs-empty");
    const docsWrap = document.getElementById("docs-table-wrap");
    const docsBody = document.getElementById("docs-table-body");

    if (docs.length === 0) {
      docsEmpty.classList.remove("d-none");
      docsWrap.classList.add("d-none");
      docsBody.innerHTML = "";
    } else {
      docsEmpty.classList.add("d-none");
      docsWrap.classList.remove("d-none");
      docsBody.innerHTML = docs
        .map(
          (doc) => `
          <tr>
            <td>${escapeHtml(doc.filename)}</td>
            <td><span class="badge-tag">${doc.type === "paper" ? "Paper" : "Notes"}</span></td>
            <td>${escapeHtml(formatBytes(doc.size_bytes))}</td>
            <td>${escapeHtml(doc.page_count)}</td>
            <td>${escapeHtml(doc.chunk_count)}</td>
            <td class="text-end">
              <button type="button" class="btn btn-sm btn-outline-secondary me-1 btn-view-pages" data-id="${escapeHtml(doc.id)}">View Text</button>
              <button type="button" class="btn btn-sm btn-outline-secondary btn-delete-doc" data-id="${escapeHtml(doc.id)}">Delete</button>
            </td>
          </tr>
        `
        )
        .join("");
    }

    // Paper Analysis checkboxes
    const papers = docs.filter((d) => d.type === "paper");
    const analyzeEmpty = document.getElementById("analyze-papers-empty");
    const analyzeList = document.getElementById("analyze-papers-list");
    if (papers.length === 0) {
      analyzeEmpty.classList.remove("d-none");
      analyzeList.innerHTML = "";
    } else {
      analyzeEmpty.classList.add("d-none");
      analyzeList.innerHTML = papers
        .map(
          (paper) => `
          <label class="paper-option d-flex align-items-center justify-content-between">
            <span class="d-flex align-items-center gap-2">
              <input type="checkbox" class="form-check-input mt-0 analyze-paper-checkbox" value="${escapeHtml(paper.id)}" checked>
              <span>${escapeHtml(paper.filename)}</span>
            </span>
            <span class="text-muted-xs">${escapeHtml(paper.page_count)} pages</span>
          </label>
        `
        )
        .join("");
    }

    // Viva document select
    const vivaSelect = document.getElementById("viva-doc-select");
    const prevValue = vivaSelect.value;
    if (docs.length === 0) {
      vivaSelect.innerHTML = '<option value="">No documents available</option>';
    } else {
      vivaSelect.innerHTML = docs
        .map(
          (doc) =>
            `<option value="${escapeHtml(doc.id)}">${escapeHtml(doc.filename)} (${doc.type === "paper" ? "Paper" : "Notes"})</option>`
        )
        .join("");
      if (docs.some((d) => d.id === prevValue)) {
        vivaSelect.value = prevValue;
      }
    }
  }

  async function loadDocuments() {
    try {
      const data = await apiRequest("/api/documents");
      state.documents = Array.isArray(data.documents) ? data.documents : [];
      renderDocumentsDependentViews();
    } catch (err) {
      showAlert(err.message);
    }
  }

  async function loadHealth() {
    try {
      const data = await apiRequest("/api/health");
      if (data.model) {
        document.getElementById("model-badge").textContent = `${data.model}`;
      }
    } catch (_err) {
      // Keep default label
    }
  }

  function renderSources(containerId, wrapId, sources) {
    const wrap = document.getElementById(wrapId);
    const list = document.getElementById(containerId);
    if (!Array.isArray(sources) || sources.length === 0) {
      wrap.classList.add("d-none");
      list.innerHTML = "";
      return;
    }
    wrap.classList.remove("d-none");
    list.innerHTML = sources
      .map(
        (src) =>
          `<span class="badge-tag">${escapeHtml(src.filename)} — Page ${escapeHtml(src.page)}</span>`
      )
      .join("");
  }

  function initPlannerMinDate() {
    const tomorrow = new Date();
    tomorrow.setDate(tomorrow.getDate() + 1);
    const yyyy = tomorrow.getFullYear();
    const mm = String(tomorrow.getMonth() + 1).padStart(2, "0");
    const dd = String(tomorrow.getDate()).padStart(2, "0");
    const dateInput = document.getElementById("plan-date");
    dateInput.min = `${yyyy}-${mm}-${dd}`;
  }

  function updateVivaUI() {
    const v = state.viva;
    const primaryBtn = document.getElementById("viva-primary-btn");
    const setupCard = document.getElementById("viva-setup-card");
    const activeWrap = document.getElementById("viva-active-wrap");
    const answerBox = document.getElementById("viva-answer-box");
    const feedbackCard = document.getElementById("viva-feedback-card");
    const summaryCard = document.getElementById("viva-summary-card");

    if (v.status === "idle") {
      setupCard.classList.remove("d-none");
      activeWrap.classList.add("d-none");
      summaryCard.classList.add("d-none");
      primaryBtn.textContent = "Start Viva";
      primaryBtn.disabled = false;
      return;
    }

    if (v.status === "awaiting_answer") {
      setupCard.classList.add("d-none");
      activeWrap.classList.remove("d-none");
      summaryCard.classList.add("d-none");
      answerBox.classList.remove("d-none");
      feedbackCard.classList.add("d-none");
      document.getElementById("viva-progress-label").textContent = `Question ${v.currentIndex} of ${v.totalQuestions}`;
      document.getElementById("viva-question-text").textContent = v.currentQuestion;
      const optionsList = document.getElementById("viva-options-list");
      optionsList.innerHTML = (v.currentOptions || [])
        .map(
          (opt) => `
          <label class="viva-option d-flex align-items-start gap-2 ${v.selectedOption === opt.label ? "is-selected" : ""}">
            <input
              type="radio"
              class="form-check-input mt-1 viva-option-radio"
              name="viva-mcq-option"
              value="${escapeHtml(opt.label)}"
              ${v.selectedOption === opt.label ? "checked" : ""}
            >
            <span><strong>${escapeHtml(opt.label)}.</strong> ${escapeHtml(opt.text)}</span>
          </label>
        `
        )
        .join("");
      primaryBtn.textContent = "Submit Answer";
      primaryBtn.disabled = false;
      return;
    }

    if (v.status === "evaluated") {
      setupCard.classList.add("d-none");
      activeWrap.classList.remove("d-none");
      summaryCard.classList.add("d-none");
      answerBox.classList.add("d-none");
      feedbackCard.classList.remove("d-none");
      const last = v.results[v.results.length - 1];
      const statusBadge = document.getElementById("viva-status-badge");
      statusBadge.classList.remove("d-none", "badge-tag-dark");
      if (last.is_correct) {
        statusBadge.textContent = "Correct";
        statusBadge.classList.add("badge-tag-dark");
      } else {
        statusBadge.textContent = "Incorrect";
      }
      document.getElementById("viva-progress-label").textContent = `Question ${v.currentIndex} of ${v.totalQuestions}`;
      document.getElementById("viva-score-badge").textContent = `${last.score} / 10`;
      document.getElementById("viva-fb-correct").textContent = last.feedback.correct;
      document.getElementById("viva-fb-missing").textContent = last.feedback.missing;
      document.getElementById("viva-fb-model").textContent = last.feedback.model_answer;
      primaryBtn.textContent = v.currentIndex >= v.totalQuestions ? "View Summary" : "Next Question";
      primaryBtn.disabled = false;
      return;
    }

    if (v.status === "summary") {
      setupCard.classList.add("d-none");
      activeWrap.classList.add("d-none");
      summaryCard.classList.remove("d-none");
      primaryBtn.textContent = "Start New Viva";
      primaryBtn.disabled = false;

      const totalEarned = v.results.reduce((sum, item) => sum + (Number(item.score) || 0), 0);
      const maxTotal = v.results.length * 10;
      const correctCount = v.results.filter((item) => item.is_correct).length;
      document.getElementById("viva-summary-doc").textContent = `${v.documentName} (${correctCount} of ${v.results.length} correct)`;
      document.getElementById("viva-total-score").textContent = `${totalEarned} / ${maxTotal}`;

      const listEl = document.getElementById("viva-summary-list");
      listEl.innerHTML = v.results
        .map(
          (item, idx) => `
          <div class="page-block mb-0">
            <div class="d-flex align-items-center justify-content-between mb-1">
              <strong>Q${idx + 1}: ${escapeHtml(item.question)}</strong>
              <span class="badge-tag ${item.is_correct ? "badge-tag-dark" : ""}">${item.is_correct ? "Correct" : "Incorrect"} (${escapeHtml(item.score)} / 10)</span>
            </div>
            <div class="text-muted-xs mb-1"><strong>Your choice:</strong> ${escapeHtml(item.answerDisplay)}</div>
            <div class="text-muted-xs mb-1"><strong>Result:</strong> ${escapeHtml(item.feedback.correct)}</div>
            <div class="text-muted-xs mb-1"><strong>Details:</strong> ${escapeHtml(item.feedback.missing)}</div>
            <div class="text-muted-xs"><strong>Correct answer:</strong> ${escapeHtml(item.feedback.model_answer)}</div>
          </div>
        `
        )
        .join("");
    }
  }

  async function fetchNextVivaQuestion() {
    const primaryBtn = document.getElementById("viva-primary-btn");
    setButtonLoading(primaryBtn, true, "Loading question...", primaryBtn.textContent);
    try {
      const data = await apiRequest("/api/viva/question", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          document_id: state.viva.documentId,
          asked: state.viva.askedQuestions,
        }),
      });
      state.viva.currentIndex += 1;
      state.viva.currentQuestion = data.question;
      state.viva.currentOptions = Array.isArray(data.options) ? data.options : [];
      state.viva.currentCorrectOption = data.correct_option || "";
      state.viva.currentExplanation = data.explanation || "";
      state.viva.selectedOption = "";
      state.viva.askedQuestions.push(data.question);
      state.viva.status = "awaiting_answer";
      updateVivaUI();
    } catch (err) {
      showAlert(err.message);
      primaryBtn.disabled = false;
      updateVivaUI();
    }
  }

  function bindEvents() {
    // Navigation
    document.querySelectorAll("[data-view]").forEach((el) => {
      el.addEventListener("click", () => switchView(el.dataset.view));
    });

    document.getElementById("dash-upload-btn").addEventListener("click", () => {
      switchView("documents");
    });

    // Document Upload
    const DIRECT_BLOB_THRESHOLD_BYTES = 4 * 1024 * 1024;

    async function uploadViaMultipart(file, docType) {
      const formData = new FormData();
      formData.append("file", file);
      formData.append("type", docType);
      return apiRequest("/api/documents", {
        method: "POST",
        body: formData,
      });
    }

    async function uploadViaPresignedBlob(file, docType) {
      const prepResponse = await fetch("/api/blob-upload", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          filename: file.name,
          size: file.size,
          type: docType,
        }),
      });

      if (prepResponse.status === 404) {
        return uploadViaMultipart(file, docType);
      }

      let prepData = {};
      try {
        prepData = await prepResponse.json();
      } catch (_err) {
        prepData = {};
      }
      if (!prepResponse.ok) {
        throw new Error(prepData.error || `Upload preparation failed (${prepResponse.status}).`);
      }

      const putResponse = await fetch(prepData.presigned_url, {
        method: "PUT",
        headers: prepData.headers || {},
        body: file,
      });
      if (!putResponse.ok) {
        let putErrText = "";
        try {
          const putJson = await putResponse.json();
          putErrText = putJson.error?.message || putJson.error || "";
        } catch (_err) {
          putErrText = "";
        }
        throw new Error(putErrText || `Direct Blob upload failed (${putResponse.status}).`);
      }

      return apiRequest("/api/documents/ingest", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          doc_id: prepData.doc_id,
          pathname: prepData.pathname,
          filename: prepData.filename,
          type: prepData.type,
        }),
      });
    }

    document.getElementById("upload-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      clearAlert();
      const fileInput = document.getElementById("pdf-file");
      const typeSelect = document.getElementById("pdf-type");
      const btn = document.getElementById("upload-submit-btn");

      const file = fileInput.files[0];
      if (!file) {
        showAlert("Select a PDF file first.");
        return;
      }
      if (!file.name.toLowerCase().endsWith(".pdf")) {
        showAlert("Only PDF files are allowed.");
        return;
      }
      if (file.size > 10 * 1024 * 1024) {
        showAlert("PDF file exceeds the 10 MB limit.");
        return;
      }

      setButtonLoading(btn, true, "Uploading & indexing...", "Upload PDF");
      try {
        const uploaded =
          file.size > DIRECT_BLOB_THRESHOLD_BYTES
            ? await uploadViaPresignedBlob(file, typeSelect.value)
            : await uploadViaMultipart(file, typeSelect.value);
        fileInput.value = "";
        await loadDocuments();
        showAlert(`Uploaded "${uploaded.filename}" (${uploaded.page_count} pages, ${uploaded.chunk_count} chunks).`, "success");
      } catch (err) {
        showAlert(err.message);
      } finally {
        setButtonLoading(btn, false, "", "Upload PDF");
      }
    });

    // Documents Actions (View Pages / Delete)
    document.getElementById("docs-table-body").addEventListener("click", async (e) => {
      const viewBtn = e.target.closest(".btn-view-pages");
      const delBtn = e.target.closest(".btn-delete-doc");

      if (viewBtn) {
        clearAlert();
        const docId = viewBtn.dataset.id;
        viewBtn.disabled = true;
        try {
          const data = await apiRequest(`/api/documents/${encodeURIComponent(docId)}/pages`);
          const card = document.getElementById("pages-preview-card");
          document.getElementById("pages-preview-title").textContent = `Extracted Text — ${data.document.filename}`;
          const body = document.getElementById("pages-preview-body");
          if (!data.pages || data.pages.length === 0) {
            body.innerHTML = '<div class="empty-state">No extracted text stored.</div>';
          } else {
            body.innerHTML = data.pages
              .map(
                (p) => `
                <div class="page-block">
                  <div class="field-label mb-1">Page ${escapeHtml(p.page)}</div>
                  <div class="output-prose">${escapeHtml(p.text)}</div>
                </div>
              `
              )
              .join("");
          }
          card.classList.remove("d-none");
        } catch (err) {
          showAlert(err.message);
        } finally {
          viewBtn.disabled = false;
        }
      }

      if (delBtn) {
        clearAlert();
        const docId = delBtn.dataset.id;
        delBtn.disabled = true;
        try {
          await apiRequest(`/api/documents/${encodeURIComponent(docId)}`, {
            method: "DELETE",
          });
          document.getElementById("pages-preview-card").classList.add("d-none");
          await loadDocuments();
          showAlert("Document deleted.", "success");
        } catch (err) {
          showAlert(err.message);
          delBtn.disabled = false;
        }
      }
    });

    document.getElementById("pages-preview-close").addEventListener("click", () => {
      document.getElementById("pages-preview-card").classList.add("d-none");
    });

    // Ask
    document.getElementById("ask-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      clearAlert();
      const question = document.getElementById("ask-input").value.trim();
      if (!question) {
        showAlert("Enter a question first.");
        return;
      }

      const btn = document.getElementById("ask-submit-btn");
      setButtonLoading(btn, true, "Searching & answering...", "Ask Question");
      try {
        const data = await apiRequest("/api/ask", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ question }),
        });
        document.getElementById("ask-empty").classList.add("d-none");
        document.getElementById("ask-result-content").classList.remove("d-none");
        document.getElementById("ask-answer-text").innerHTML = formatSafeMarkdownText(data.answer);
        renderSources("ask-sources-list", "ask-sources-wrap", data.sources);
      } catch (err) {
        showAlert(err.message);
      } finally {
        setButtonLoading(btn, false, "", "Ask Question");
      }
    });

    // Exam Answer Generation
    document.getElementById("answer-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      clearAlert();
      const question = document.getElementById("answer-input").value.trim();
      const marks = Number(document.getElementById("answer-marks").value);
      if (!question) {
        showAlert("Enter an exam question first.");
        return;
      }

      const btn = document.getElementById("answer-submit-btn");
      setButtonLoading(btn, true, "Generating answer...", "Generate Answer");
      try {
        const data = await apiRequest("/api/answer", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ question, marks }),
        });
        document.getElementById("answer-empty").classList.add("d-none");
        document.getElementById("answer-result-content").classList.remove("d-none");
        const badge = document.getElementById("answer-marks-badge");
        badge.textContent = `${data.marks} Marks`;
        badge.classList.remove("d-none");
        document.getElementById("answer-output-text").innerHTML = formatSafeMarkdownText(data.answer);
        renderSources("answer-sources-list", "answer-sources-wrap", data.sources);
      } catch (err) {
        showAlert(err.message);
      } finally {
        setButtonLoading(btn, false, "", "Generate Answer");
      }
    });

    // Paper Analysis
    document.getElementById("analyze-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      clearAlert();
      const selectedIds = Array.from(
        document.querySelectorAll(".analyze-paper-checkbox:checked")
      ).map((cb) => cb.value);

      if (selectedIds.length === 0) {
        showAlert("Select at least one question paper to analyze.");
        return;
      }

      const btn = document.getElementById("analyze-submit-btn");
      setButtonLoading(btn, true, "Analyzing papers...", "Analyze Papers");
      try {
        const data = await apiRequest("/api/analyze", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ paper_ids: selectedIds }),
        });

        const topicsBody = document.getElementById("analyze-topics-body");
        topicsBody.innerHTML = (data.topics || [])
          .map(
            (t) => `
            <tr>
              <td><strong>${escapeHtml(t.topic)}</strong></td>
              <td>${escapeHtml(t.count)}</td>
              <td>${escapeHtml(t.total_marks)}</td>
              <td>${(t.sample_questions || []).map((q) => `<div>${escapeHtml(q)}</div>`).join("")}</td>
            </tr>
          `
          )
          .join("");

        const questionsBody = document.getElementById("analyze-questions-body");
        questionsBody.innerHTML = (data.questions || [])
          .map(
            (q) => `
            <tr>
              <td>${escapeHtml(q.question)}</td>
              <td><span class="badge-tag">${escapeHtml(q.topic)}</span></td>
              <td>${escapeHtml(q.marks)}</td>
              <td>${escapeHtml(q.reason)}</td>
            </tr>
          `
          )
          .join("");

        document.getElementById("analyze-results").classList.remove("d-none");
      } catch (err) {
        showAlert(err.message);
      } finally {
        setButtonLoading(btn, false, "", "Analyze Papers");
      }
    });

    // Study Planner
    document.getElementById("planner-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      clearAlert();
      const dateVal = document.getElementById("plan-date").value;
      const hoursVal = Number(document.getElementById("plan-hours").value);
      const topicsVal = document.getElementById("plan-topics").value.trim();

      if (!dateVal || !topicsVal) {
        showAlert("Enter an exam date and at least one topic.");
        return;
      }

      const btn = document.getElementById("planner-submit-btn");
      setButtonLoading(btn, true, "Building plan...", "Generate Plan");
      try {
        const data = await apiRequest("/api/plan", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            date: dateVal,
            hours: hoursVal,
            topics: topicsVal,
          }),
        });

        const tbody = document.getElementById("plan-table-body");
        tbody.innerHTML = (data.plan || [])
          .map(
            (day) => `
            <tr>
              <td>Day ${escapeHtml(day.day)}${day.is_revision ? ' <span class="badge-tag badge-tag-dark">Revision</span>' : ""}</td>
              <td>${escapeHtml(day.date)}</td>
              <td>${escapeHtml(day.hours)}h</td>
              <td>${(day.topics || []).map((t) => `<span class="badge-tag me-1 mb-1">${escapeHtml(t)}</span>`).join("")}</td>
              <td>${(day.tasks || []).map((task) => `<div>${escapeHtml(task)}</div>`).join("")}</td>
            </tr>
          `
          )
          .join("");

        document.getElementById("plan-empty").classList.add("d-none");
        document.getElementById("plan-table-wrap").classList.remove("d-none");
      } catch (err) {
        showAlert(err.message);
      } finally {
        setButtonLoading(btn, false, "", "Generate Plan");
      }
    });

    // Viva option selection
    document.getElementById("viva-options-list").addEventListener("change", (e) => {
      const radio = e.target.closest(".viva-option-radio");
      if (!radio) return;
      state.viva.selectedOption = radio.value;
      document.querySelectorAll("#viva-options-list .viva-option").forEach((lbl) => {
        const input = lbl.querySelector(".viva-option-radio");
        lbl.classList.toggle("is-selected", Boolean(input && input.checked));
      });
    });

    // Viva Primary Action Button
    document.getElementById("viva-primary-btn").addEventListener("click", async () => {
      clearAlert();
      const v = state.viva;

      if (v.status === "idle") {
        const docSelect = document.getElementById("viva-doc-select");
        const docId = docSelect.value;
        if (!docId) {
          showAlert("Upload a document first to start a viva session.");
          return;
        }
        const docObj = state.documents.find((d) => d.id === docId);
        v.documentId = docId;
        v.documentName = docObj ? docObj.filename : "";
        v.totalQuestions = Number(document.getElementById("viva-count-select").value) || 5;
        v.currentIndex = 0;
        v.currentQuestion = "";
        v.currentOptions = [];
        v.currentCorrectOption = "";
        v.currentExplanation = "";
        v.selectedOption = "";
        v.askedQuestions = [];
        v.results = [];
        await fetchNextVivaQuestion();
        return;
      }

      if (v.status === "awaiting_answer") {
        const selected = v.selectedOption;
        if (!selected) {
          showAlert("Select one option before submitting.");
          return;
        }
        const selectedObj = (v.currentOptions || []).find((opt) => opt.label === selected);
        const answerDisplay = selectedObj ? `${selectedObj.label}. ${selectedObj.text}` : selected;
        const primaryBtn = document.getElementById("viva-primary-btn");
        setButtonLoading(primaryBtn, true, "Evaluating...", "Submit Answer");
        try {
          const evalData = await apiRequest("/api/viva/evaluate", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              document_id: v.documentId,
              question: v.currentQuestion,
              answer: selected,
              options: v.currentOptions,
              correct_option: v.currentCorrectOption,
              explanation: v.currentExplanation,
            }),
          });
          v.results.push({
            question: v.currentQuestion,
            answer: selected,
            answerDisplay,
            is_correct: Boolean(evalData.is_correct),
            score: evalData.score,
            feedback: evalData.feedback,
          });
          v.status = "evaluated";
          updateVivaUI();
        } catch (err) {
          showAlert(err.message);
          updateVivaUI();
        }
        return;
      }

      if (v.status === "evaluated") {
        if (v.currentIndex >= v.totalQuestions) {
          v.status = "summary";
          updateVivaUI();
        } else {
          await fetchNextVivaQuestion();
        }
        return;
      }

      if (v.status === "summary") {
        v.status = "idle";
        updateVivaUI();
      }
    });

    document.getElementById("viva-end-btn").addEventListener("click", () => {
      if (state.viva.results.length > 0) {
        state.viva.status = "summary";
      } else {
        state.viva.status = "idle";
      }
      updateVivaUI();
    });
  }

  document.addEventListener("DOMContentLoaded", async () => {
    initPlannerMinDate();
    bindEvents();
    updateVivaUI();
    await Promise.all([loadDocuments(), loadHealth()]);
  });
})();

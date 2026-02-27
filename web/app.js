(() => {
  const page = document.body.dataset.page;
  if (page === "input") {
    initInputPage();
  } else if (page === "canvas") {
    initCanvasPage();
  }

  function $(id) {
    return document.getElementById(id);
  }

  function initInputPage() {
    const confirmBtn = $("confirmBtn");
    const errorMsg = $("errorMsg");
    const runMode = $("runMode");
    const manualBridgeInteractionGroup = $("manualBridgeInteractionGroup");
    const manualBridgeInteractionMode = $("manualBridgeInteractionMode");
    const uploadZone = $("uploadZone");
    const referenceFile = $("referenceFile");
    const referencePreview = $("referencePreview");
    const referenceStatus = $("referenceStatus");
    const samBackend = $("samBackend");
    const samApiKeyGroup = $("samApiKeyGroup");
    const samApiKeyInput = $("samApiKey");
    let uploadedReferencePath = null;

    function syncManualBridgeUi() {
      const isManualBridge = runMode && runMode.value === "manual_bridge";
      if (manualBridgeInteractionGroup) {
        manualBridgeInteractionGroup.hidden = !isManualBridge;
      }
    }

    function syncSamApiKeyVisibility() {
      const shouldShow =
        samBackend &&
        (samBackend.value === "fal" || samBackend.value === "roboflow");
      if (samApiKeyGroup) {
        samApiKeyGroup.hidden = !shouldShow;
      }
      if (!shouldShow && samApiKeyInput) {
        samApiKeyInput.value = "";
      }
    }

    if (samBackend) {
      samBackend.addEventListener("change", syncSamApiKeyVisibility);
      syncSamApiKeyVisibility();
    }
    if (runMode) {
      runMode.addEventListener("change", syncManualBridgeUi);
      syncManualBridgeUi();
    }

    if (uploadZone && referenceFile) {
      uploadZone.addEventListener("click", () => referenceFile.click());
      uploadZone.addEventListener("dragover", (event) => {
        event.preventDefault();
        uploadZone.classList.add("dragging");
      });
      uploadZone.addEventListener("dragleave", () => {
        uploadZone.classList.remove("dragging");
      });
      uploadZone.addEventListener("drop", async (event) => {
        event.preventDefault();
        uploadZone.classList.remove("dragging");
        const file = event.dataTransfer.files[0];
        if (file) {
          const uploadedPath = await uploadReference(file, confirmBtn, referencePreview, referenceStatus);
          if (uploadedPath) {
            uploadedReferencePath = uploadedPath;
          }
        }
      });
      referenceFile.addEventListener("change", async () => {
        const file = referenceFile.files[0];
        if (file) {
          const uploadedPath = await uploadReference(file, confirmBtn, referencePreview, referenceStatus);
          if (uploadedPath) {
            uploadedReferencePath = uploadedPath;
          }
        }
      });
    }

    confirmBtn.addEventListener("click", async () => {
      errorMsg.textContent = "";
      const methodText = $("methodText").value.trim();
      if (!methodText) {
        errorMsg.textContent = "Please provide method text.";
        return;
      }

      confirmBtn.disabled = true;
      confirmBtn.textContent = "Starting...";

      const payload = {
        method_text: methodText,
        provider: $("provider").value,
        run_mode: runMode ? runMode.value : "original",
        manual_bridge_interaction_mode: manualBridgeInteractionMode
          ? manualBridgeInteractionMode.value
          : "chat_only",
        api_key: $("apiKey").value.trim() || null,
        optimize_iterations: parseInt($("optimizeIterations").value, 10),
        reference_image_path: uploadedReferencePath,
        sam_backend: $("samBackend").value,
        sam_api_key: $("samApiKey").value.trim() || null,
      };
      if (payload.sam_backend === "local") {
        payload.sam_api_key = null;
      }

      try {
        const response = await fetch("/api/run", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
        });

        if (!response.ok) {
          const text = await response.text();
          throw new Error(text || "Request failed");
        }

        const data = await response.json();
        window.location.href = `/canvas.html?job=${encodeURIComponent(data.job_id)}`;
      } catch (err) {
        errorMsg.textContent = err.message || "Failed to start job";
        confirmBtn.disabled = false;
        confirmBtn.textContent = "Confirm -> Canvas";
      }
    });
  }

  async function uploadReference(file, confirmBtn, previewEl, statusEl) {
    if (!file.type.startsWith("image/")) {
      statusEl.textContent = "Only image files are supported.";
      return null;
    }

    confirmBtn.disabled = true;
    statusEl.textContent = "Uploading reference...";

    const formData = new FormData();
    formData.append("file", file);

    try {
      const response = await fetch("/api/upload", {
        method: "POST",
        body: formData,
      });

      if (!response.ok) {
        const text = await response.text();
        throw new Error(text || "Upload failed");
      }

      const data = await response.json();
      statusEl.textContent = `Using uploaded reference: ${data.name}`;
      if (previewEl) {
        previewEl.src = data.url || "";
        previewEl.classList.add("visible");
      }
      return data.path || null;
    } catch (err) {
      statusEl.textContent = err.message || "Upload failed";
      return null;
    } finally {
      confirmBtn.disabled = false;
    }
  }

  async function initCanvasPage() {
    const params = new URLSearchParams(window.location.search);
    const jobId = params.get("job");
    const statusText = $("statusText");
    const jobIdEl = $("jobId");
    const artifactPanel = $("artifactPanel");
    const artifactList = $("artifactList");
    const toggle = $("artifactToggle");
    const logToggle = $("logToggle");
    const logPanel = $("logPanel");
    const logBody = $("logBody");
    const iframe = $("svgEditorFrame");
    const fallback = $("svgFallback");
    const fallbackObject = $("fallbackObject");
    const manualPanel = $("manualBridgePanel");
    const manualStageText = $("manualStageText");
    const manualMessage = $("manualMessage");
    const manualPromptLink = $("manualPromptLink");
    const manualPromptPreview = $("manualPromptPreview");
    const step1Section = $("step1Section");
    const step4Section = $("step4Section");
    const manualDoneSection = $("manualDoneSection");
    const step1ImageInput = $("step1ImageInput");
    const step4SvgInput = $("step4SvgInput");
    const submitStep1Btn = $("submitStep1Btn");
    const submitStep4Btn = $("submitStep4Btn");

    if (!jobId) {
      statusText.textContent = "Missing job id";
      return;
    }

    jobIdEl.textContent = jobId;

    toggle.addEventListener("click", () => {
      artifactPanel.classList.toggle("open");
    });

    logToggle.addEventListener("click", () => {
      logPanel.classList.toggle("open");
    });

    let svgEditAvailable = false;
    let svgEditPath = null;
    try {
      const configRes = await fetch("/api/config");
      if (configRes.ok) {
        const config = await configRes.json();
        svgEditAvailable = Boolean(config.svgEditAvailable);
        svgEditPath = config.svgEditPath || null;
      }
    } catch (err) {
      svgEditAvailable = false;
    }

    if (svgEditAvailable && svgEditPath) {
      iframe.src = svgEditPath;
    } else {
      fallback.classList.add("active");
      iframe.style.display = "none";
    }

    let svgReady = false;
    let pendingSvgText = null;

    iframe.addEventListener("load", () => {
      svgReady = true;
      if (pendingSvgText) {
        tryLoadSvg(pendingSvgText);
        pendingSvgText = null;
      }
    });

    const stepMap = {
      figure: { step: 1, label: "Figure generated" },
      samed: { step: 2, label: "SAM3 segmentation" },
      icon_raw: { step: 3, label: "Icons extracted" },
      icon_nobg: { step: 3, label: "Icons refined" },
      template_svg: { step: 4, label: "Template SVG ready" },
      optimized_template_svg: { step: 4, label: "Template optimized" },
      final_svg: { step: 5, label: "Final SVG ready" },
    };

    let currentStep = 0;
    let manualMode = false;
    let manualState = null;

    const artifacts = new Set();

    function upsertArtifactsFromState(state) {
      if (!state || !Array.isArray(state.artifacts)) {
        return;
      }
      for (const item of state.artifacts) {
        if (!item || !item.path || !item.url) {
          continue;
        }
        if (artifacts.has(item.path)) {
          continue;
        }
        artifacts.add(item.path);
        addArtifactCard(artifactList, item);
      }
    }

    async function fetchManualState() {
      try {
        const response = await fetch(`/api/manual_bridge/${jobId}/state`);
        if (!response.ok) {
          return null;
        }
        return await response.json();
      } catch (err) {
        return null;
      }
    }

    async function loadPromptPreview(url) {
      if (!url || !manualPromptPreview) {
        return;
      }
      try {
        const response = await fetch(url);
        if (!response.ok) {
          return;
        }
        manualPromptPreview.textContent = await response.text();
      } catch (err) {
        manualPromptPreview.textContent = "";
      }
    }

    function setManualSections(stage) {
      if (!step1Section || !step4Section || !manualDoneSection) {
        return;
      }
      step1Section.classList.add("is-hidden");
      step4Section.classList.add("is-hidden");
      manualDoneSection.classList.add("is-hidden");

      if (stage === "awaiting_step1_figure") {
        step1Section.classList.remove("is-hidden");
      } else if (stage === "awaiting_step4_template") {
        step4Section.classList.remove("is-hidden");
      } else if (stage === "completed" || stage === "done") {
        manualDoneSection.classList.remove("is-hidden");
      }
    }

    async function renderManualState(state) {
      if (!manualPanel || !state) {
        return;
      }
      manualPanel.classList.remove("is-hidden");
      manualState = state;
      manualStageText.textContent = state.stage || "-";
      manualMessage.textContent = state.done
        ? "Run finished."
        : state.process_running
          ? "Running current phase..."
          : "Waiting for manual input.";
      upsertArtifactsFromState(state);
      setManualSections(state.stage);

      const promptUrl =
        state.stage === "awaiting_step1_figure"
          ? state.prompts?.step1
          : state.stage === "awaiting_step4_template"
            ? state.prompts?.step4
            : state.prompts?.step4 || state.prompts?.step1 || null;

      if (manualPromptLink) {
        if (promptUrl) {
          manualPromptLink.classList.remove("is-hidden");
          manualPromptLink.href = promptUrl;
        } else {
          manualPromptLink.classList.add("is-hidden");
          manualPromptLink.removeAttribute("href");
        }
      }
      if (manualPromptPreview) {
        manualPromptPreview.textContent = "";
      }
      if (promptUrl) {
        await loadPromptPreview(promptUrl);
      }
    }

    async function submitManualFile(url, file) {
      const formData = new FormData();
      formData.append("file", file);
      const response = await fetch(url, {
        method: "POST",
        body: formData,
      });
      if (!response.ok) {
        const text = await response.text();
        throw new Error(text || "Submit failed");
      }
      return await response.json();
    }

    if (submitStep1Btn) {
      submitStep1Btn.addEventListener("click", async () => {
        if (!step1ImageInput || !step1ImageInput.files || !step1ImageInput.files[0]) {
          manualMessage.textContent = "Please choose a step1 image first.";
          return;
        }
        submitStep1Btn.disabled = true;
        manualMessage.textContent = "Submitting step1 image...";
        try {
          await submitManualFile(
            `/api/manual_bridge/${jobId}/submit_step1`,
            step1ImageInput.files[0]
          );
          manualMessage.textContent = "Step1 image submitted.";
        } catch (err) {
          manualMessage.textContent = err.message || "Step1 submit failed";
        } finally {
          submitStep1Btn.disabled = false;
          const state = await fetchManualState();
          if (state) {
            await renderManualState(state);
          }
        }
      });
    }

    if (submitStep4Btn) {
      submitStep4Btn.addEventListener("click", async () => {
        if (!step4SvgInput || !step4SvgInput.files || !step4SvgInput.files[0]) {
          manualMessage.textContent = "Please choose a step4 SVG first.";
          return;
        }
        submitStep4Btn.disabled = true;
        manualMessage.textContent = "Submitting step4 SVG...";
        try {
          await submitManualFile(
            `/api/manual_bridge/${jobId}/submit_step4`,
            step4SvgInput.files[0]
          );
          manualMessage.textContent = "Step4 SVG submitted.";
        } catch (err) {
          manualMessage.textContent = err.message || "Step4 submit failed";
        } finally {
          submitStep4Btn.disabled = false;
          const state = await fetchManualState();
          if (state) {
            await renderManualState(state);
          }
        }
      });
    }

    const initialManualState = await fetchManualState();
    if (initialManualState) {
      manualMode = true;
      await renderManualState(initialManualState);
      statusText.textContent = "Manual bridge waiting";
    }

    const eventSource = new EventSource(`/api/events/${jobId}`);
    let isFinished = false;

    eventSource.addEventListener("artifact", async (event) => {
      const data = JSON.parse(event.data);
      if (!artifacts.has(data.path)) {
        artifacts.add(data.path);
        addArtifactCard(artifactList, data);
      }

      if (
        data.kind === "template_svg" ||
        data.kind === "optimized_template_svg" ||
        data.kind === "final_svg"
      ) {
        await loadSvgAsset(data.url);
      }

      if (stepMap[data.kind] && stepMap[data.kind].step > currentStep) {
        currentStep = stepMap[data.kind].step;
        statusText.textContent = `Step ${currentStep}/5 - ${stepMap[data.kind].label}`;
      }
    });

    eventSource.addEventListener("status", async (event) => {
      const data = JSON.parse(event.data);
      if (data.state === "started") {
        statusText.textContent = manualMode
          ? `Running (${data.stage || "manual"})`
          : "Running";
      } else if (data.state === "awaiting_manual_input") {
        statusText.textContent = data.stage
          ? `Waiting manual input (${data.stage})`
          : "Waiting manual input";
      } else if (data.state === "finished") {
        if (manualMode) {
          const state = await fetchManualState();
          if (state && !state.done) {
            await renderManualState(state);
            statusText.textContent = `Waiting manual input (${state.stage || "-"})`;
            return;
          }
        }
        isFinished = true;
        if (typeof data.code === "number" && data.code !== 0) {
          statusText.textContent = `Failed (code ${data.code})`;
        } else {
          statusText.textContent = "Done";
        }
      }

      if (manualMode) {
        const state = await fetchManualState();
        if (state) {
          await renderManualState(state);
        }
      }
    });

    eventSource.addEventListener("log", (event) => {
      const data = JSON.parse(event.data);
      appendLogLine(logBody, data);
    });

    eventSource.onerror = () => {
      if (isFinished) {
        eventSource.close();
        return;
      }
      statusText.textContent = "Disconnected";
    };

    if (manualMode) {
      window.setInterval(async () => {
        if (isFinished) {
          return;
        }
        const state = await fetchManualState();
        if (state) {
          await renderManualState(state);
          if (state.done) {
            isFinished = true;
          }
        }
      }, 3000);
    }

    async function loadSvgAsset(url) {
      let svgText = "";
      try {
        const response = await fetch(url);
        svgText = await response.text();
      } catch (err) {
        return;
      }

      if (svgEditAvailable) {
        if (!svgEditPath) {
          return;
        }
        if (!svgReady) {
          pendingSvgText = svgText;
          return;
        }

        const loaded = tryLoadSvg(svgText);
        if (!loaded) {
          iframe.src = `${svgEditPath}?url=${encodeURIComponent(url)}`;
        }
      } else {
        fallbackObject.data = url;
      }
    }

    function tryLoadSvg(svgText) {
      if (!iframe.contentWindow) {
        return false;
      }

      const win = iframe.contentWindow;
      if (win.svgEditor && typeof win.svgEditor.loadFromString === "function") {
        win.svgEditor.loadFromString(svgText);
        return true;
      }
      if (win.svgCanvas && typeof win.svgCanvas.setSvgString === "function") {
        win.svgCanvas.setSvgString(svgText);
        return true;
      }
      return false;
    }
  }

  function appendLogLine(container, data) {
    const line = `[${data.stream}] ${data.line}`;
    const lines = container.textContent.split("\n").filter(Boolean);
    lines.push(line);
    if (lines.length > 200) {
      lines.splice(0, lines.length - 200);
    }
    container.textContent = lines.join("\n");
    container.scrollTop = container.scrollHeight;
  }

  function addArtifactCard(container, data) {
    const card = document.createElement("a");
    card.className = "artifact-card";
    card.href = data.url;
    card.target = "_blank";
    card.rel = "noreferrer";

    const imageKinds = new Set(["figure", "samed", "icon_raw", "icon_nobg"]);
    if (imageKinds.has(data.kind)) {
      const img = document.createElement("img");
      img.src = data.url;
      img.alt = data.name;
      img.loading = "lazy";
      card.appendChild(img);
    } else {
      const thumb = document.createElement("div");
      thumb.className = "artifact-thumb";
      thumb.textContent = data.kind === "manual_prompt_step1" || data.kind === "manual_prompt_step4"
        ? "prompt"
        : (data.name || "file").split(".").pop();
      card.appendChild(thumb);
    }

    const meta = document.createElement("div");
    meta.className = "artifact-meta";

    const name = document.createElement("div");
    name.className = "artifact-name";
    name.textContent = data.name;

    const badge = document.createElement("div");
    badge.className = "artifact-badge";
    badge.textContent = formatKind(data.kind);

    meta.appendChild(name);
    meta.appendChild(badge);
    card.appendChild(meta);
    container.prepend(card);
  }

  function formatKind(kind) {
    switch (kind) {
      case "figure":
        return "figure";
      case "samed":
        return "samed";
      case "icon_raw":
        return "icon raw";
      case "icon_nobg":
        return "icon no-bg";
      case "template_svg":
        return "template";
      case "optimized_template_svg":
        return "template+";
      case "final_svg":
        return "final";
      case "boxlib":
        return "boxlib";
      case "manual_prompt_step1":
        return "prompt s1";
      case "manual_prompt_step4":
        return "prompt s4";
      case "log":
        return "log";
      default:
        return "artifact";
    }
  }
})();

(() => {
      const $ = (selector) => document.querySelector(selector);
      const storage = {
        get(key) { try { return window.sessionStorage.getItem(key) || ""; } catch (_) { return ""; } },
        set(key, value) { try { window.sessionStorage.setItem(key, value); } catch (_) {} },
        remove(key) { try { window.sessionStorage.removeItem(key); } catch (_) {} },
      };
      const embedded = window.videoDashboardTransport.embedded();
      const state = { token: embedded ? "" : storage.get("selfie-video-token"), apiBase: (embedded ? "" : storage.get("selfie-video-api-base")) || window.location.origin, config: null, channels: [], capabilities: [], playerUrl: "", restorePending: false, connecting: false, refreshing: false, jobsPage: 0, jobsSequence: 0, mediaSequence: 0 };
      const iconButton = (icon, label, action, danger = false) => {
        const button = document.createElement("button"); button.type = "button"; button.className = `icon-button ${danger ? "danger" : "secondary"}`;
        button.title = label; button.setAttribute("aria-label", label); button.innerHTML = window.selfieIcons[icon] || "";
        button.addEventListener("click", () => Promise.resolve(action()).catch(error => setMessage("#jobs-message", error.message, true)));
        return button;
      };
      const setMessage = (selector, text, error = false) => { const node = $(selector); node.textContent = text || ""; node.classList.toggle("error", Boolean(error)); };
      const sectionErrors = new Map();
      const loadSection = async (selector, action) => {
        try {
          await action();
          if (sectionErrors.has(selector) && $(selector).textContent === sectionErrors.get(selector)) setMessage(selector, "");
          $(selector).classList.remove("error"); sectionErrors.delete(selector);
        }
        catch (error) { sectionErrors.set(selector, error.message); setMessage(selector, error.message, true); }
        setMessage("#dashboard-message", [...sectionErrors.values()].join("；"), sectionErrors.size > 0);
        const connectionLabel = sectionErrors.size ? "部分数据未加载" : embedded ? "AstrBot 已连接" : "已连接";
        for (const selector of ["#connection-state", "#workspace-connection"]) {
          const connection = $(selector);
          connection.textContent = connectionLabel;
          connection.classList.toggle("error", sectionErrors.size > 0);
          connection.classList.remove("loading");
        }
      };
      let pendingConfirmation = null;
      const confirmAction = (message) => {
        if (pendingConfirmation) return Promise.resolve(false);
        return new Promise(resolve => {
          pendingConfirmation = {resolve, focus: document.activeElement};
          $("#confirm-message").textContent = message; $("#confirm-overlay").hidden = false;
          $("#confirm-cancel").focus();
        });
      };
      const finishConfirmation = (accepted) => {
        const pending = pendingConfirmation; pendingConfirmation = null;
        $("#confirm-overlay").hidden = true;
        if (pending) { pending.focus?.focus(); pending.resolve(accepted); }
      };
      const api = async (path, options = {}) => {
        const writing = path === "/api/config" && options.method === "PUT";
        if (writing && state.configWriting) throw new Error("配置正在保存，请稍后操作。");
        if (writing) state.configWriting = true;
        try {
          if (window.videoDashboardTransport.embedded()) return await window.videoDashboardTransport.api(path, options);
          const base = state.apiBase.replace(/\/+$/, "");
          const response = await fetch(`${base}${path}`, { ...options, headers: { "Content-Type": "application/json", Authorization: `Bearer ${state.token}`, ...(options.headers || {}) } });
          const data = await response.json().catch(() => ({}));
          if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`);
          return data;
        } finally { if (writing) state.configWriting = false; }
      };
      const modelsOf = (channel) => {
        const value = channel.enabled_models !== undefined ? channel.enabled_models : (channel.models || channel.model || []);
        return Array.isArray(value) ? value : String(value).split(/[\n,;]+/).map((part) => part.trim()).filter(Boolean);
      };
      const showApp = (visible) => { $("#login-view").hidden = embedded || visible; $("#embedded-view").hidden = !embedded || visible; $("#app-view").hidden = !visible; document.body.classList.toggle("authed", visible); document.documentElement.classList.toggle("embedded-dashboard-ready", embedded && visible); };
      const loadConfig = async () => {
        const data = await api("/api/config");
        state.config = data;
        state.channels = data.video_channels || [];
        state.capabilities = [];
        renderChannels();
        renderSettings();
        showApp(true);
        await Promise.all([
          loadSection("#generation-message", async () => { state.capabilities = (await api("/api/capabilities")).targets || []; renderTestTargets(); }),
          loadSection("#jobs-message", loadJobs),
          loadSection("#backups-message", loadBackups),
          loadSection("#status-service", loadHealth),
        ]);
      };
      const loadHealth = async () => {
        const health = await api("/api/health");
        $("#status-version").textContent = health.version || "-";
        const labels = {ready: "已启用", starting: "启动中", disabled: "已停用", restore_pending: "待重启恢复"};
        $("#status-service").textContent = labels[health.status] || health.status || "未知";
        $("#status-channels").textContent = health.enabled_channels ?? "-";
        $("#status-models").textContent = health.enabled_models ?? "-";
        for (const status of ["queued", "running", "succeeded", "failed"]) $("#status-" + status).textContent = health.jobs?.[status] ?? "-";
      };
      const renderChannels = () => {
        const body = $("#channelList"); body.replaceChildren();
        $("#channels-empty").hidden = state.channels.length > 0;
        for (const [index, channel] of state.channels.entries()) {
          const row = document.createElement("article"); row.className = "card channel-card";
          const heading = document.createElement("div"); heading.className = "channel-row";
          const details = document.createElement("div");
          const name = document.createElement("strong"); name.textContent = channel.name;
          const summary = document.createElement("div"); summary.className = "actions channel-summary";
          const cache = document.createElement("span"); cache.className = "pill gray"; cache.textContent = `缓存 ${channel.models_cache?.length || 0}`;
          const count = document.createElement("span"); count.className = "pill green"; count.textContent = `启用模型 ${modelsOf(channel).length}`;
          const toggle = document.createElement("label"); toggle.className = "check-row channel-state-toggle";
          const status = document.createElement("span"); status.className = `pill${channel.enabled === false ? " gray" : ""}`; status.textContent = channel.enabled === false ? "已停用" : "使用中";
          const checkbox = document.createElement("input"); checkbox.type = "checkbox"; checkbox.checked = channel.enabled !== false; checkbox.setAttribute("role", "switch"); checkbox.setAttribute("aria-label", `启用渠道 ${channel.name}`);
          checkbox.addEventListener("change", async () => {
            checkbox.disabled = true;
            const channels = state.channels.map((item, i) => i === index ? {...item, enabled: checkbox.checked} : item);
            try { await saveConfig("#config-message", {video_channels: channels}); }
            catch (error) { checkbox.checked = channel.enabled !== false; setMessage("#config-message", error.message, true); }
            finally { checkbox.disabled = false; }
          });
          toggle.append(status, checkbox); summary.append(cache, count, toggle); details.append(name, summary);
          const actions = document.createElement("div"); actions.className = "actions channel-actions";
          actions.append(iconButton("pencil", "编辑渠道", () => openChannel(index)), iconButton("copy", "复制渠道", async () => {
            const copy = {...channel, channel_id: "", copy_from_channel_id: channel.channel_id};
            let suffix = 1; do { copy.name = `${channel.name.slice(0, 68)}-copy-${suffix++}`; } while (state.channels.some(item => item.name === copy.name));
            try { await saveConfig("#config-message", {video_channels: [...state.channels, copy]}); }
            catch (error) { setMessage("#config-message", error.message, true); }
          }), iconButton("trash-2", "删除渠道", () => removeChannel(index), true));
          heading.append(details, actions); row.append(heading); body.append(row);
        }
        renderTestTargets();
      };
      const renderTestTargets = () => {
        const select = $("#test-target"); const prior = select.value; select.replaceChildren();
        for (const channel of state.channels.filter((item) => item.enabled !== false)) {
          for (const model of modelsOf(channel)) {
            const option = document.createElement("option"); option.value = `${channel.name}\n${model}`; option.textContent = `${channel.name} / ${model}`; select.append(option);
          }
        }
        if ([...select.options].some(option => option.value === prior)) select.value = prior;
        $("#target-state").textContent = !select.options.length ? "暂无启用的视频模型" : !state.capabilities.length ? "模型能力尚未加载" : "";
        window.videoGenerationForm.update(state.capabilities, state.config?.video?.enable !== false && !state.restorePending);
      };
      const renderSettings = () => {
        const video = state.config.video || {};
        $("#setting-duration").value = video.default_duration ?? 5;
        if (!$("#test-prompt").value) $("#test-duration").value = video.default_duration ?? 5;
        $("#setting-concurrency").value = video.max_concurrent_tasks ?? 1;
        $("#setting-queue-limit").value = video.max_pending_tasks ?? 20;
        $("#setting-cooldown").value = video.user_cooldown_seconds ?? 5;
        $("#setting-timeout").value = video.global_timeout ?? 600;
        $("#setting-poll").value = video.poll_interval ?? 5;
        $("#setting-download").value = video.max_download_mb ?? 512;
        $("#setting-retention").value = video.max_saved_videos ?? 100;
        $("#setting-enabled").checked = video.enable !== false;
        $("#setting-reuse-persona").checked = video.reuse_image_persona !== false;
        $("#setting-persona-image").value = video.persona_image || "";
        $("#setting-prompt-en").checked = video.prompt_en_enable === true;
        $("#setting-prompt-en-mode").value = video.prompt_en_mode === "always" ? "always" : "if_cjk";
        $("#setting-prompt-en-template").value = video.prompt_en_template || "";
        $("#setting-prompt-en-provider").value = video.prompt_en_provider_id || "";
        window.videoModelPriority.load(state.config);
        const permission = state.config.permission || {};
        $("#setting-usable-users").value = Array.isArray(permission.usable_users) ? permission.usable_users.join("\n") : (permission.usable_users || "");
        $("#setting-blocked-users").value = Array.isArray(permission.blocked_users) ? permission.blocked_users.join("\n") : (permission.blocked_users || "");
        window.videoGenerationForm.update(state.capabilities, video.enable !== false && !state.restorePending);
      };
      const renderJobs = (jobs) => {
        const body = $("#jobs-body"); body.replaceChildren();
        $("#jobs-empty").hidden = jobs.length > 0;
        for (const job of jobs) {
          const row = document.createElement("tr");
          const statusLabels = { queued: "排队中", running: "生成中", succeeded: "已完成", failed: "失败", cancelled: "已取消" };
          const statusLabel = job.status === "succeeded" && job.media_available === false ? "已完成（视频文件已清理）" : (statusLabels[job.status] || job.status);
          const values = [job.id, statusLabel, job.prompt, [job.channel_name, job.model].filter(Boolean).join(" / ") || "-", new Date(job.updated_at * 1000).toLocaleString()];
          for (const [index, value] of values.entries()) {
            const cell = document.createElement("td"); cell.textContent = value || "-";
            if (index === 0) cell.className = "mono";
            if (index === 1) { const badge = document.createElement("span"); badge.className = `job-status ${job.status}`; badge.textContent = value; cell.replaceChildren(badge); }
            if (index === 2 && job.error) { const detail = document.createElement("div"); detail.className = "message error"; detail.textContent = job.error; cell.append(detail); }
            row.append(cell);
          }
          const actions = document.createElement("td"); actions.className = "actions";
          if (job.status === "succeeded") {
            if (job.media_available !== false) {
              actions.append(iconButton("play", "播放视频", () => playJob(job.id)), document.createTextNode(" "), iconButton("download", "下载视频", () => downloadJob(job.id)));
            } else {
              actions.textContent = "视频文件已清理";
            }
          } else if (job.status === "queued" || job.status === "running") {
            actions.append(iconButton("square", "取消任务", () => cancelJob(job.id)));
          } else if (job.status === "failed" || job.status === "cancelled") {
            actions.append(iconButton("rotate-ccw", "重试任务", () => retryJob(job.id)));
          }
          if (job.error) actions.title = job.error;
          row.append(actions); body.append(row);
        }
      };
      const loadJobs = async () => {
        const sequence = ++state.jobsSequence;
        const query = new URLSearchParams();
        if ($("#job-status").value) query.set("status", $("#job-status").value);
        if ($("#job-search").value.trim()) query.set("q", $("#job-search").value.trim());
        query.set("limit", "51"); query.set("offset", String(state.jobsPage * 50));
        const result = await api(`/api/jobs?${query.toString()}`);
        if (sequence !== state.jobsSequence) return;
        const rows = result.jobs || []; renderJobs(rows.slice(0, 50));
        window.videoGenerationForm.jobs(rows);
        $("#jobs-prev").disabled = state.jobsPage === 0; $("#jobs-next").disabled = rows.length <= 50;
        $("#jobs-page").textContent = `第 ${state.jobsPage + 1} 页`;
      };
      const formatBytes = (value) => {
        const size = Number(value) || 0;
        if (size < 1024 * 1024) return `${Math.ceil(size / 1024)} KiB`;
        return `${(size / (1024 * 1024)).toFixed(1)} MiB`;
      };
      const loadBackups = async () => {
        const result = await api("/api/backups");
        state.restorePending = result.restore_pending === true;
        window.videoGenerationForm.update(state.capabilities, state.config?.video?.enable !== false && !state.restorePending);
        const body = $("#backups-body"); body.replaceChildren();
        $("#backups-empty").hidden = (result.items || []).length > 0;
        $("#create-backup").disabled = state.restorePending;
        $("#restore-upload").disabled = state.restorePending;
        $("#restore-state").textContent = state.restorePending ? "恢复已准备，重启插件后生效；新任务已暂停。" : "";
        for (const backup of result.items || []) {
          const row = document.createElement("tr");
          const id = document.createElement("td"); id.className = "mono"; id.textContent = backup.id;
          const created = document.createElement("td"); created.textContent = new Date(backup.created_at * 1000).toLocaleString();
          const size = document.createElement("td"); size.textContent = formatBytes(backup.size);
          const actions = document.createElement("td"); actions.className = "actions";
          const download = iconButton("download", "下载备份", () => downloadBackup(backup.id));
          const restore = iconButton("rotate-ccw", "恢复备份", () => restoreBackup(backup.id)); restore.disabled = state.restorePending;
          const remove = iconButton("trash-2", "删除备份", () => deleteBackup(backup.id), true);
          actions.append(download, document.createTextNode(" "), restore, document.createTextNode(" "), remove);
          row.append(id, created, size, actions); body.append(row);
        }
      };
      const downloadBackup = async (backupId) => {
        try {
          if (window.videoDashboardTransport.embedded()) { await window.videoDashboardTransport.download(`/api/backups/${encodeURIComponent(backupId)}/download`, `video-data-${backupId}.zip`); return; }
          const response = await fetch(`${state.apiBase.replace(/\/+$/, "")}/api/backups/${encodeURIComponent(backupId)}/download`, { headers: { Authorization: `Bearer ${state.token}` } });
          if (!response.ok) throw new Error("下载备份失败。");
          const blob = await response.blob(); const url = URL.createObjectURL(blob);
          const link = document.createElement("a"); link.href = url; link.download = `video-data-${backupId}.zip`; link.click(); setTimeout(() => URL.revokeObjectURL(url), 1000);
        } catch (error) { setMessage("#backups-message", error.message, true); }
      };
      const restoreBackup = async (backupId) => {
        if (!await confirmAction(`从备份 ${backupId} 替换当前任务记录和视频文件？插件必须重启后才会应用。`)) return;
        try { await api(`/api/backups/${encodeURIComponent(backupId)}/restore`, { method: "POST" }); setMessage("#backups-message", "恢复已准备；重启插件后生效。"); await loadBackups(); }
        catch (error) { setMessage("#backups-message", error.message, true); }
      };
      const deleteBackup = async (backupId) => {
        if (!await confirmAction(`删除备份 ${backupId}？`)) return;
        try { await api(`/api/backups/${encodeURIComponent(backupId)}`, { method: "DELETE" }); setMessage("#backups-message", "备份已删除。"); await loadBackups(); }
        catch (error) { setMessage("#backups-message", error.message, true); }
      };
      const openChannel = (index = -1) => {
        const channel = index >= 0 ? state.channels[index] : { name: "", provider_type: "agnes", base_url: "", enabled_models: [], enabled: true, has_api_key: false, poll_interval: 5 };
        $("#channel-index").value = index;
        $("#channel-title").textContent = index >= 0 ? "编辑视频渠道" : "添加视频渠道";
        $("#channel-name").value = channel.name || "";
        $("#channel-provider").value = channel.provider_type || "agnes";
        $("#channel-base").value = channel.base_url || "";
        $("#channel-models").value = modelsOf(channel).join("\n");
        $("#channel-model-providers").value = channel.model_provider_types ? JSON.stringify(channel.model_provider_types, null, 2) : "";
        $("#channel-key").value = "";
        $("#channel-key").placeholder = channel.has_api_key ? "已配置密钥；留空保留，输入新值可轮换" : "新渠道需要填写 API Key";
        $("#channel-proxy").value = channel.proxy || "";
        $("#channel-poll").value = channel.poll_interval || 5;
        $("#channel-enabled").checked = channel.enabled !== false;
        window.videoChannelEditor.open(channel);
        setMessage("#channel-message", "");
        $("#channel-overlay").hidden = false;
        $("#channel-name").focus();
      };
      const removeChannel = async (index) => {
        if (!await confirmAction(`删除渠道“${state.channels[index].name}”？`)) return;
        try { await saveConfig("#config-message", {video_channels: state.channels.filter((item, i) => i !== index)}); }
        catch (error) { setMessage("#config-message", error.message, true); }
      };
      const saveConfig = async (messageSelector, patch = {}) => {
        const data = await api("/api/config", { method: "PUT", body: JSON.stringify(patch) });
        state.config = data.config; state.channels = data.config.video_channels || [];
        await loadSection("#generation-message", async () => { state.capabilities = (await api("/api/capabilities")).targets || []; });
        renderChannels(); renderSettings();
        await loadSection("#status-service", loadHealth);
        setMessage(messageSelector, "已保存。");
      };
      const playJob = async (jobId) => {
        const sequence = ++state.mediaSequence;
        $("#player-overlay").hidden = false; setMessage("#player-message", "正在读取视频…");
        let blob;
        try {
          if (window.videoDashboardTransport.embedded()) blob = await window.videoDashboardTransport.media(jobId, () => sequence === state.mediaSequence);
          else {
            const response = await fetch(`${state.apiBase.replace(/\/+$/, "")}/api/media/${encodeURIComponent(jobId)}`, { headers: { Authorization: `Bearer ${state.token}` } });
            if (!response.ok) throw new Error("读取视频失败。");
            blob = await response.blob();
          }
        } catch (error) { if (sequence === state.mediaSequence) setMessage("#player-message", error.message, true); return; }
        if (sequence !== state.mediaSequence || $("#player-overlay").hidden) return;
        if (state.playerUrl) URL.revokeObjectURL(state.playerUrl);
        state.playerUrl = URL.createObjectURL(blob); $("#video-player").src = state.playerUrl; setMessage("#player-message", "");
      };
      const downloadJob = async (jobId) => {
        try {
          if (window.videoDashboardTransport.embedded()) { await window.videoDashboardTransport.download(`/api/media/${encodeURIComponent(jobId)}`, `${jobId}.mp4`); return; }
          const response = await fetch(`${state.apiBase.replace(/\/+$/, "")}/api/media/${encodeURIComponent(jobId)}?download=1`, { headers: { Authorization: `Bearer ${state.token}` } });
          if (!response.ok) throw new Error("读取视频失败。");
          const blob = await response.blob(); const url = URL.createObjectURL(blob);
          const link = document.createElement("a"); link.href = url; link.download = `${jobId}.mp4`; link.click(); setTimeout(() => URL.revokeObjectURL(url), 1000);
        } catch (error) { setMessage("#jobs-message", error.message, true); }
      };
      const cancelJob = async (jobId) => {
        try { await api(`/api/jobs/${encodeURIComponent(jobId)}/cancel`, { method: "POST" }); setMessage("#jobs-message", `已请求取消任务 ${jobId}。`); await loadJobs(); }
        catch (error) { setMessage("#jobs-message", error.message, true); }
      };
      const retryJob = async (jobId) => {
        if (!await confirmAction(`重新提交任务 ${jobId}？上游可能会再次计费。`)) return;
        try { const result = await api(`/api/jobs/${encodeURIComponent(jobId)}/retry`, { method: "POST" }); setMessage("#jobs-message", `已创建新任务 ${result.job_id}。`); await loadJobs(); }
        catch (error) { setMessage("#jobs-message", error.message, true); }
      };
      $("#login-form").addEventListener("submit", async (event) => {
        event.preventDefault(); state.token = $("#token-input").value.trim(); state.apiBase = $("#api-base-input").value.trim().replace(/\/+$/, "");
        await enterApp();
      });
      $("#logout-button").addEventListener("click", () => { if (embedded) return; storage.remove("selfie-video-token"); storage.remove("selfie-video-api-base"); state.token = ""; closePlayer(); finishConfirmation(false); document.querySelectorAll(".overlay").forEach(node => { node.hidden = true; }); $("#channel-key").value = ""; $("#token-input").value = ""; showApp(false); });
      $("#reload-all").addEventListener("click", async () => {
        if (state.refreshing) return;
        state.refreshing = true; $("#reload-all").disabled = true;
        try { await loadConfig(); }
        catch (error) { setMessage("#dashboard-message", error.message, true); }
        finally { state.refreshing = false; $("#reload-all").disabled = false; }
      });
      const activateTab = (tab) => {
        const button = [...document.querySelectorAll("nav [data-tab]")].find((item) => item.dataset.tab === tab);
        if (!button) return;
        document.querySelectorAll("nav [data-tab]").forEach((item) => {
          const active = item === button;
          item.setAttribute("aria-selected", String(active));
          item.classList.toggle("active", active);
          if (active) item.setAttribute("aria-current", "page");
          else item.removeAttribute("aria-current");
        });
        document.querySelectorAll("main > section").forEach((section) => {
          section.hidden = section.id !== `panel-${tab}`;
          section.classList.toggle("active", !section.hidden);
        });
      };
      document.querySelectorAll("nav [data-tab]").forEach((button) => button.addEventListener("click", () => activateTab(button.dataset.tab)));
      document.querySelectorAll("[data-nav-target]").forEach((link) => link.addEventListener("click", () => activateTab(link.dataset.navTarget)));
      $("#add-channel").addEventListener("click", () => openChannel());
      $("#refresh-channel-models").addEventListener("click", () => {
        for (const id of ["#channel-name", "#channel-base"]) if (!$(id).reportValidity()) return;
        const prior = state.channels[Number($("#channel-index").value)] || {};
        const keys = $("#channel-key").value.split(/[\n\r,;]+/).map(item => item.trim()).filter(Boolean);
        void window.videoChannelEditor.refresh(api, {
          ...prior, name: $("#channel-name").value.trim(), base_url: $("#channel-base").value.trim(),
          provider_type: $("#channel-provider").value, proxy: $("#channel-proxy").value.trim(), api_key: keys[0] || "", api_keys: keys,
        });
      });
      $("#save-priority").addEventListener("click", async () => {
        const config = await window.videoModelPriority.save(api);
        if (config) { state.config = config; state.channels = config.video_channels || []; renderChannels(); await loadSection("#status-service", loadHealth); }
      });
      $("#channel-form").addEventListener("submit", async (event) => {
        event.preventDefault();
        const index = Number($("#channel-index").value);
        const prior = index >= 0 ? state.channels[index] : {};
        const apiKeys = $("#channel-key").value.split(/[\n\r,;]+/).map((item) => item.trim()).filter(Boolean);
        if (index < 0 && !apiKeys.length && $("#channel-enabled").checked && $("#channel-models").value) { setMessage("#channel-message", "启用新渠道必须填写 API Key。", true); return; }
        let modelProviderTypes = {};
        try {
          modelProviderTypes = JSON.parse($("#channel-model-providers").value || "{}");
          if (!modelProviderTypes || Array.isArray(modelProviderTypes) || typeof modelProviderTypes !== "object") throw new Error("格式不正确");
          if (Object.values(modelProviderTypes).some((value) => !["agnes", "openai_video"].includes(value))) throw new Error("协议值只能为 agnes 或 openai_video");
        } catch (error) { setMessage("#channel-message", `逐模型协议 JSON 无效：${error.message}`, true); return; }
        let editorValues;
        try { editorValues = window.videoChannelEditor.values(); }
        catch (error) { setMessage("#channel-message", error.message, true); return; }
        const channel = {
          ...prior,
          ...editorValues,
          name: $("#channel-name").value.trim(),
          provider_type: $("#channel-provider").value,
          base_url: $("#channel-base").value.trim(),
          enabled_models: $("#channel-models").value.split(/[\n,;]+/).map((item) => item.trim()).filter(Boolean),
          model_provider_types: modelProviderTypes,
          api_key: apiKeys[0] || "",
          api_keys: apiKeys,
          proxy: $("#channel-proxy").value.trim(),
          poll_interval: Number($("#channel-poll").value) || 5,
          enabled: $("#channel-enabled").checked && Boolean($("#channel-models").value)
        };
        const channels = index >= 0 ? state.channels.map((item, i) => i === index ? channel : item) : [...state.channels, channel];
        const submit = event.submitter || $("#channel-form button[type=submit]"); submit.disabled = true;
        try { await saveConfig("#channel-message", {video_channels: channels}); $("#channel-overlay").hidden = true; $("#channel-key").value = ""; }
        catch (error) { setMessage("#channel-message", error.message, true); }
        finally { submit.disabled = false; }
      });
      $("#save-settings").addEventListener("click", async () => {
        for (const input of document.querySelectorAll(".settings-grid input")) if (!input.reportValidity()) return;
        const video = {
          ...state.config.video,
          enable: $("#setting-enabled").checked,
          default_duration: Number($("#setting-duration").value) || 5,
          max_concurrent_tasks: Number($("#setting-concurrency").value) || 1,
          max_pending_tasks: Number($("#setting-queue-limit").value) || 20,
          user_cooldown_seconds: Number($("#setting-cooldown").value) || 0,
          global_timeout: Number($("#setting-timeout").value) || 600,
          poll_interval: Number($("#setting-poll").value) || 5,
          max_download_mb: Number($("#setting-download").value) || 512,
          max_saved_videos: Number($("#setting-retention").value) || 100,
          reuse_image_persona: $("#setting-reuse-persona").checked,
          persona_image: $("#setting-persona-image").value.trim(),
          prompt_en_enable: $("#setting-prompt-en").checked,
          prompt_en_mode: $("#setting-prompt-en-mode").value,
          prompt_en_template: $("#setting-prompt-en-template").value,
          prompt_en_provider_id: $("#setting-prompt-en-provider").value.trim()
        };
        const permission = {
          ...state.config.permission,
          usable_users: $("#setting-usable-users").value,
          blocked_users: $("#setting-blocked-users").value
        };
        try { await saveConfig("#settings-message", {video, permission}); }
        catch (error) { setMessage("#settings-message", error.message, true); }
      });
      $("#create-backup").addEventListener("click", async () => {
        if (!await confirmAction("创建包含任务记录与关联视频文件的本地 ZIP 备份？")) return;
        const button = $("#create-backup"); button.disabled = true;
        try { const result = await api("/api/backups", { method: "POST", body: "{}" }); setMessage("#backups-message", `备份已创建：${result.backup.id}`); await loadBackups(); }
        catch (error) { setMessage("#backups-message", error.message, true); }
        finally { button.disabled = state.restorePending; }
      });
      $("#restore-upload").addEventListener("click", async () => {
        const file = $("#backup-file").files[0];
        if (!file) { setMessage("#backups-message", "请选择 ZIP 备份文件。", true); return; }
        if (!await confirmAction(`从“${file.name}”替换当前任务记录和视频文件？插件必须重启后才会应用。`)) return;
        const form = new FormData(); form.append("file", file);
        try {
          if (window.videoDashboardTransport.embedded()) await window.videoDashboardTransport.upload(file);
          else {
            const response = await fetch(`${state.apiBase.replace(/\/+$/, "")}/api/backups/upload/restore`, { method: "POST", headers: { Authorization: `Bearer ${state.token}` }, body: form });
            const result = await response.json().catch(() => ({}));
            if (!response.ok) throw new Error(result.error || `HTTP ${response.status}`);
          }
          setMessage("#backups-message", "恢复已准备；重启插件后生效。"); await loadBackups();
        } catch (error) { setMessage("#backups-message", error.message, true); }
      });
      $("#probe-button").addEventListener("click", async () => {
        const [channel_name, model] = $("#test-target").value.split("\n");
        if (!channel_name || !model) { setMessage("#generation-message", "请先选择渠道和模型。", true); return; }
        const button = $("#probe-button"); button.disabled = true; button.textContent = "检查中…";
        try {
          const result = await api("/api/probe", { method: "POST", body: JSON.stringify({ channel_name, model }) });
          const types = Array.isArray(result.supported_endpoint_types) ? `（目录端点：${result.supported_endpoint_types.join(", ") || "未公布"}）` : "";
          setMessage("#generation-message", `${result.message || "模型目录检查完成。"}${types}`);
        } catch (error) { setMessage("#generation-message", error.message, true); }
        finally { button.disabled = false; button.textContent = "检查能力"; }
      });
      $("#generation-form").addEventListener("submit", async event => {
        event.preventDefault();
        let request;
        try { request = window.videoGenerationForm.request(); }
        catch (error) { setMessage("#generation-message", error.message, true); return; }
        if (!await confirmAction("这会向上游提交真实视频生成请求，可能产生费用。继续？")) return;
        const button = $("#test-button"); button.disabled = true; setMessage("#generation-message", "正在提交…");
        try {
          const result = await api("/api/test", { method: "POST", body: JSON.stringify(request) });
          window.videoGenerationForm.submitted(result.job_id); setMessage("#generation-message", `任务已受理：${result.job_id}。`);
          state.jobsPage = 0; $("#job-status").value = ""; $("#job-search").value = ""; await loadJobs();
        }
        catch (error) { setMessage("#generation-message", error.message, true); }
        finally { button.disabled = !$("#test-target").value || state.restorePending || state.config?.video?.enable === false; }
      });
      $("#refresh-jobs").addEventListener("click", () => loadJobs().catch((error) => setMessage("#jobs-message", error.message, true)));
      $("#job-status").addEventListener("change", () => { state.jobsPage = 0; loadJobs().catch((error) => setMessage("#jobs-message", error.message, true)); });
      let searchTimer;
      $("#job-search").addEventListener("input", () => { state.jobsPage = 0; clearTimeout(searchTimer); searchTimer = setTimeout(() => loadJobs().catch((error) => setMessage("#jobs-message", error.message, true)), 250); });
      $("#clear-job-filter").addEventListener("click", () => { state.jobsPage = 0; $("#job-status").value = ""; $("#job-search").value = ""; loadJobs().catch((error) => setMessage("#jobs-message", error.message, true)); });
      $("#jobs-prev").addEventListener("click", () => { state.jobsPage = Math.max(0, state.jobsPage - 1); loadJobs().catch(error => setMessage("#jobs-message", error.message, true)); });
      $("#jobs-next").addEventListener("click", () => { state.jobsPage += 1; loadJobs().catch(error => setMessage("#jobs-message", error.message, true)); });
      document.querySelectorAll("[data-close]").forEach((button) => button.addEventListener("click", () => { $("#" + button.dataset.close).hidden = true; }));
      const closePlayer = () => { state.mediaSequence += 1; $("#video-player").pause(); $("#video-player").removeAttribute("src"); $("#video-player").load(); if (state.playerUrl) URL.revokeObjectURL(state.playerUrl); state.playerUrl = ""; $("#player-overlay").hidden = true; };
      $("#player-overlay").addEventListener("click", (event) => { if (event.target.id === "player-overlay") closePlayer(); });
      $("#player-overlay").querySelector("[data-close]").addEventListener("click", closePlayer);
      document.addEventListener("keydown", event => {
        if (!$("#confirm-overlay").hidden) {
          if (event.key === "Escape") { event.preventDefault(); finishConfirmation(false); }
          if (event.key === "Tab") {
            const buttons = [...$("#confirm-overlay").querySelectorAll("button")];
            const index = buttons.indexOf(document.activeElement);
            event.preventDefault(); buttons[(index + (event.shiftKey ? buttons.length - 1 : 1)) % buttons.length].focus();
          }
          return;
        }
        if (event.key !== "Escape" || $("#selectPickerModal").classList.contains("show")) return;
        if (!$("#player-overlay").hidden) closePlayer();
        else $("#channel-overlay").hidden = true;
      });
      $("#confirm-form").addEventListener("submit", event => { event.preventDefault(); finishConfirmation(true); });
      for (const selector of ["#confirm-cancel", "#confirm-close"]) $(selector).addEventListener("click", () => finishConfirmation(false));
      $("#confirm-overlay").addEventListener("click", event => { if (event.target.id === "confirm-overlay") finishConfirmation(false); });
      const enterApp = async () => {
        if (state.connecting) return;
        state.connecting = true;
        $("#embedded-retry").hidden = true; $("#login-form button").disabled = true;
        setMessage(embedded ? "#embedded-message" : "#login-message", embedded ? "正在连接 AstrBot 管理通道..." : "正在登录...");
        $("#embedded-title").textContent = "管理页连接中";
        try {
          await loadConfig();
          if (!embedded) { storage.set("selfie-video-token", state.token); storage.set("selfie-video-api-base", state.apiBase); }
          setMessage("#login-message", "");
        } catch (error) {
          showApp(false);
          if (embedded) { $("#embedded-title").textContent = "管理页连接失败"; $("#embedded-retry").hidden = false; }
          else { storage.remove("selfie-video-token"); state.token = ""; }
          setMessage(embedded ? "#embedded-message" : "#login-message", error.message, true);
        } finally { state.connecting = false; $("#login-form button").disabled = false; }
      };
      $("#embedded-retry").addEventListener("click", () => { window.videoDashboardTransport.retry(); void enterApp(); });
      $("#api-base-input").value = state.apiBase;
      showApp(false);
      if (embedded) { document.documentElement.classList.add("embedded-dashboard"); void enterApp(); }
      else if (state.token) { $("#token-input").value = state.token; void enterApp(); }
      window.renderSelfieIcons();
      let polling = false;
      setInterval(async () => {
        if (polling || state.connecting || state.refreshing || $("#app-view").hidden || document.hidden) return;
        polling = true;
        try { await Promise.all([loadSection("#jobs-message", loadJobs), loadSection("#status-service", loadHealth)]); }
        finally { polling = false; }
      }, 5000);
    })();

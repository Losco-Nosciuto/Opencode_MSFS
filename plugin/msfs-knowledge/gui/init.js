const plugin = require("@opencode/plugin")
const ui = require("@opencode/ui")

const STATE_KEYS = {
  green: "state.green",
  yellow: "state.yellow",
  red: "state.red",
}

const STATE_VARIANT = {
  green: "success",
  yellow: "warning",
  red: "danger",
}

const STATE_ICON = {
  green: "msfs-ok",
  yellow: "msfs-warn",
  red: "msfs-off",
}

function previewSummary(t, preview) {
  const lines = []
  lines.push(t(preview.action === "activate" ? "preview.action.activate" : "preview.action.deactivate"))
  lines.push(t(preview.changed ? "preview.changed" : "preview.unchanged"))
  for (const item of preview.files || []) {
    const actionKey = `preview.file.${item.action}`
    const translated = t(actionKey)
    const action = translated === actionKey ? t("preview.file.unknown", { action: item.action }) : translated
    lines.push(`- ${action}: ${item.path}`)
  }
  if (preview.backup) lines.push(t("preview.backup", { path: preview.backup }))
  if (preview.warnings?.length) lines.push(t("preview.warnings", { count: preview.warnings.length }))
  return lines.join("\n")
}

module.exports = plugin.defineWindow((ctx) => {
  const App = ctx.GetService("App")
  const Dialog = ctx.GetService("Dialog")
  const I18n = ctx.GetService("I18n")
  const Popover = ctx.GetService("Popover")
  const Server = ctx.GetService("Server")
  const changed = ctx.CreateSignal()
  const t = (key, vars) => I18n.T(key, vars)
  const stateLabel = (state) => t(STATE_KEYS[state] || "state.unknown")
  const errorText = (code) => {
    if (!code) return t("error.unknown")
    const key = `error.${code}`
    const text = t(key)
    return text === key ? t("error.unknown") : text
  }
  const statusMessage = (current) => {
    if (current.code === "RELOAD_REQUIRED") {
      return t(current.active ? "status.RELOAD_REQUIRED_ACTIVE" : "status.RELOAD_REQUIRED_INACTIVE")
    }
    const key = `status.${current.code || "UNVERIFIED"}`
    const text = t(key)
    return text === key ? t("status.UNVERIFIED") : text
  }

  let status = {
    state: "yellow",
    code: "UNVERIFIED",
    message: "",
    active: false,
    toolsRegistered: false,
    reloadRequired: false,
    operational: false,
  }
  let error = ""
  let busy = ""
  let lastDirectory = null
  let retryTimer = null
  let refreshing = false

  function currentRoute() {
    try {
      return App.Route() || null
    } catch {
      return null
    }
  }

  function hasCurrentProject() {
    const route = currentRoute()
    return Boolean(route && typeof route.directory === "string" && route.directory.trim())
  }

  function rpcPayload(res) {
  const value = res?.json
  if (value && typeof value === "object" && Object.prototype.hasOwnProperty.call(value, "output")) return value.output
  return value
}

function setFailure(message) {
    status = {
      ...status,
      state: "yellow",
      code: "GUI_STATUS_UNAVAILABLE",
      message,
      operational: false,
    }
  }

  function scheduleRetry() {
    if (retryTimer) return
    retryTimer = setTimeout(() => {
      retryTimer = null
      refresh()
    }, 1500)
  }

  function refresh() {
    if (!hasCurrentProject()) {
      lastDirectory = null
      changed.Fire()
      return
    }
    if (refreshing) return
    const route = currentRoute()
    lastDirectory = route?.directory || null
    refreshing = true
    task.spawn(async () => {
      let retry = false
      try {
        const options = route?.directory ? { directory: route.directory } : undefined
        const res = await Server.RpcAsync("msfs", "status", {}, options)
        const payload = rpcPayload(res)
        if (res?.ok && payload && payload.state) {
          status = payload
          error = ""
        } else {
          setFailure("GUI_STATUS_UNAVAILABLE_RPC")
          error = ""
          retry = true
        }
      } catch (cause) {
        setFailure("GUI_STATUS_UNAVAILABLE")
        error = String(cause?.message || cause)
        retry = true
      }
      refreshing = false
      changed.Fire()
      if (retry && hasCurrentProject()) scheduleRetry()
    })
  }

  async function call(method, input, directory) {
    const options = directory ? { directory } : undefined
    return await Server.RpcAsync("msfs", method, input, options)
  }

  async function runProjectAction(action) {
    if (busy) return
    busy = action
    error = ""
    changed.Fire()
    const directory = currentRoute()?.directory
    try {
      const preview = await call("preview", { action }, directory)
      const previewData = rpcPayload(preview)
      if (!preview?.ok || !previewData?.ok) {
        error = previewData?.error?.code ? errorText(previewData.error.code) : t("error.previewFailed")
        busy = ""
        refresh()
        changed.Fire()
        return
      }
      const summary = previewSummary(t, previewData.preview)
      const confirmed = await Dialog.ConfirmAsync({
        title: t(action === "activate" ? "confirm.activate.title" : "confirm.deactivate.title"),
        body: summary,
        confirmLabel: t(action === "activate" ? "confirm.activate.label" : "confirm.deactivate.label"),
        cancelLabel: t("confirm.cancel"),
        destructive: action === "deactivate",
      })
      if (!confirmed) {
        busy = ""
        changed.Fire()
        return
      }
      const applied = await call("apply", { action, precondition: previewData.precondition }, directory)
      const appliedData = rpcPayload(applied)
      if (!applied?.ok || !appliedData?.ok) {
        error = appliedData?.error?.code ? errorText(appliedData.error.code) : t("error.applyFailed")
        if (appliedData?.status) status = appliedData.status
        else refresh()
      } else {
        status = appliedData.status || status
        error = ""
      }
    } catch (cause) {
      error = String(cause?.message || cause)
      refresh()
    }
    busy = ""
    changed.Fire()
  }

  async function reloadLocation() {
    if (busy) return
    busy = "reload"
    error = ""
    changed.Fire()
    try {
      const confirmed = await Dialog.ConfirmAsync({
        title: t("confirm.reload.title"),
        body: t("confirm.reload.body"),
        confirmLabel: t("confirm.reload.label"),
        cancelLabel: t("confirm.cancel"),
        destructive: true,
      })
      if (!confirmed) {
        busy = ""
        changed.Fire()
        return
      }
      const res = await Server.RequestAsync("POST", "/api/location/reload")
      if (!res?.ok) {
        error = t("error.reloadFailed")
      }
      await new Promise((resolve) => setTimeout(resolve, 1200))
      refresh()
    } catch (cause) {
      error = String(cause?.message || cause)
      refresh()
    }
    busy = ""
    changed.Fire()
  }


  // --- V3.6 native Form approval orchestration ---------------------------
  const activeApprovals = new Map()
  let approvalCreating = null
  let approvalBusy = false

  function approvalTitleKey(question) {
    return question?.kind === "operation" ? "approval.operation.title" : "approval.title"
  }

  function approvalDescription(question) {
    if (question?.kind === "operation") {
      const op = question.operation || {}
      const summary = op.title || op.entryId || op.op || ""
      return t("approval.operation.description", { index: (question.index || 0) + 1, total: question.total || 0, summary })
    }
    return t("approval.description")
  }

  function approvalField(question) {
    const initial = question?.kind !== "operation"
    const opts = []
    if (initial) {
      opts.push({ value: question.options.approve_all, label: t("approval.option.approve_all"), description: t("approval.option.approve_all.desc") })
      opts.push({ value: question.options.single_entry, label: t("approval.option.single_entry"), description: t("approval.option.single_entry.desc") })
      opts.push({ value: question.options.deny, label: t("approval.option.deny"), description: t("approval.option.deny.desc") })
    } else {
      opts.push({ value: question.options.approve, label: t("approval.option.approve"), description: t("approval.option.approve.desc") })
      opts.push({ value: question.options.deny, label: t("approval.option.deny"), description: t("approval.option.deny.desc") })
    }
    return {
      key: "decision",
      type: "string",
      title: t(approvalTitleKey(question)),
      description: approvalDescription(question),
      required: true,
      custom: true,
      options: opts,
    }
  }

  async function createApprovalForm(session) {
    const question = session.question
    if (!question || !session.sessionId) return
    if (approvalCreating === session.approvalId) return
    approvalCreating = session.approvalId
    try {
      const options = session.projectRoot ? { directory: session.projectRoot } : undefined
      const payload = {
        title: t("approval.title"),
        metadata: {
          kind: "msfs-knowledge-approval",
          approvalId: session.approvalId,
          proposalId: session.proposalId,
          batchDigest: session.batchDigest,
          sessionId: session.sessionId,
          projectRoot: session.projectRoot,
          expiresAt: session.expiresAt,
        },
        fields: [approvalField(question)],
      }
      const res = await Server.RequestAsync("POST", `/api/session/${encodeURIComponent(session.sessionId)}/form`, payload, options)
      const data = rpcPayload(res)
      const formId = data?.data?.id
      if (!res?.ok || !formId) return
      const attach = await call("approvalAttach", { approvalId: session.approvalId, formId, sessionId: session.sessionId }, session.projectRoot)
      if (!attach?.ok) return
      activeApprovals.set(session.approvalId, { ...session, formId })
    } catch {
    } finally {
      approvalCreating = null
    }
  }

  async function resolveApprovalForm(session) {
    const options = session.projectRoot ? { directory: session.projectRoot } : undefined
    const path = `/api/session/${encodeURIComponent(session.sessionId)}/form/${encodeURIComponent(session.formId)}`
    if (!session.sessionId || !session.formId) return
    try {
      const res = await Server.RequestAsync("GET", path, undefined, options)
      if (!res?.ok) {
        activeApprovals.delete(session.approvalId)
        await call("approvalInvalidate", { approvalId: session.approvalId, formId: session.formId }, session.projectRoot).catch(() => {})
        return
      }
      const data = rpcPayload(res)?.data
      const state = data?.state
      if (!state || state.status === "pending") return
      activeApprovals.delete(session.approvalId)
      if (state.status === "cancelled") {
        await call("approvalAnswer", { approvalId: session.approvalId, formId: session.formId, cancelled: true }, session.projectRoot)
        return
      }
      if (state.status === "answered") {
        const answer = state.answer?.decision
        const result = await call("approvalAnswer", { approvalId: session.approvalId, formId: session.formId, answer: String(answer ?? "") }, session.projectRoot)
        const out = rpcPayload(result)
        if (out?.ok && out?.kind === "next_question" && out?.question) {
          await createApprovalForm(out)
        }
      }
    } catch {
    }
  }

  function approvalTick() {
    if (approvalBusy) return
    const route = currentRoute()
    if (!route || !route.sessionId || !route.directory) return
    approvalBusy = true
    task.spawn(async () => {
      try {
        const res = await call("approvalSync", { sessionId: route.sessionId }, route.directory)
        const out = rpcPayload(res)
        const sessions = Array.isArray(out?.sessions) ? out.sessions : []
        for (const session of sessions) {
          if (session.formId) {
            if (!activeApprovals.has(session.approvalId)) activeApprovals.set(session.approvalId, session)
          } else if (session.question && (session.status === "awaiting_form" || session.status === "selecting")) {
            if (!activeApprovals.has(session.approvalId)) await createApprovalForm(session)
          }
        }
        for (const session of Array.from(activeApprovals.values())) {
          await resolveApprovalForm(session)
        }
      } catch {
      } finally {
        approvalBusy = false
      }
    })
  }

  setInterval(approvalTick, 1500)

  ctx.AddPopover({
    id: "status",
    title: t("app.name"),
    width: 340,
    render: (view) => {
      const current = status
      const children = [
        ui.row({ gap: 8, align: "center" }, [
          ui.badge({ text: stateLabel(current.state), variant: STATE_VARIANT[current.state] || "warning" }),
          ui.text(t("app.name"), { size: 13, weight: "semibold" }),
        ]),
        ui.text(statusMessage(current), { size: 12, color: "text-weak", wrap: true }),
      ]
      if (error) {
        children.push(ui.text(error, { size: 12, color: "status-danger", wrap: true }))
      }
      const buttons = []
      if (current.active === true) {
        buttons.push(
          ui.button({
            text: t(busy === "deactivate" ? "action.deactivating" : "action.deactivate"),
            variant: "danger",
            size: "small",
            disabled: Boolean(busy),
            onPress: view.Handler(() => task.spawn(() => runProjectAction("deactivate"))),
          }),
        )
      } else if (current.state === "red") {
        buttons.push(
          ui.button({
            text: t(busy === "activate" ? "action.activating" : "action.activate"),
            variant: "primary",
            size: "small",
            disabled: Boolean(busy),
            onPress: view.Handler(() => task.spawn(() => runProjectAction("activate"))),
          }),
        )
      }
      if (current.reloadRequired === true) {
        buttons.push(
          ui.button({
            text: t(busy === "reload" ? "action.reloading" : "action.reload"),
            variant: "neutral",
            size: "small",
            disabled: Boolean(busy),
            onPress: view.Handler(() => task.spawn(() => reloadLocation())),
          }),
        )
      }
      if (buttons.length) children.push(ui.row({ gap: 8, align: "center" }, buttons))
      if (busy) children.push(ui.text(t("action.busy"), { size: 11, color: "text-weak" }))
      return ui.col({ w: "full", pad: 12, gap: 10, fill: "bg-base" }, children)
    },
  })

  ctx.AddTitlebarItem({
    id: "status",
    alwaysInTitlebar: true,
    show: () => {
      if (!hasCurrentProject()) return null
      return {
        label: t("app.name"),
        title: t("titlebar.title", { name: t("app.name"), state: stateLabel(status.state), message: statusMessage(status) }),
        icon: STATE_ICON[status.state] || STATE_ICON.yellow,
        busy: Boolean(busy),
      }
    },
    run: () => {
      refresh()
      Popover.Toggle({
        id: "status",
        anchorKey: "plugin-titlebar-msfs-knowledge.status",
        side: "bottom",
        align: "end",
      })
    },
  })

  try {
    I18n.Changed.Connect(() => changed.Fire())
  } catch {}

  try {
    App.RouteChanged.Connect(() => {
      const route = currentRoute()
      if (route && route.directory !== lastDirectory) refresh()
      else changed.Fire()
      approvalTick()
    })
  } catch {}

  refresh()
})

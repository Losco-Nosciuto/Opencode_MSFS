import { Rpc } from "@opencode/plugin/rpc"

const status = {
  type: "object",
  properties: {
    state: { type: "string", enum: ["green", "yellow", "red"] },
    code: { type: "string" },
    message: { type: "string" },
    active: { type: "boolean" },
    projectRoot: { type: ["string", "null"] },
    toolsRegistered: { type: "boolean" },
    reloadRequired: { type: "boolean" },
    operational: { type: "boolean" },
  },
  required: ["state", "code", "message", "active", "toolsRegistered", "reloadRequired", "operational"],
  additionalProperties: true,
}

const action = { type: "string", enum: ["activate", "deactivate"] }

export const MsfsRpc = Rpc.define({
  id: "msfs",
  methods: {
    status: {
      input: { type: "object", properties: {}, additionalProperties: false },
      output: status,
    },
    preview: {
      input: {
        type: "object",
        properties: { action },
        required: ["action"],
        additionalProperties: false,
      },
      output: {
        type: "object",
        properties: {
          ok: { type: "boolean" },
          precondition: {
            type: "object",
            properties: {
              action,
              projectRoot: { type: "string" },
              token: { type: "string" },
            },
            required: ["action", "projectRoot", "token"],
            additionalProperties: false,
          },
          preview: { type: "object", additionalProperties: true },
          error: { type: "object", additionalProperties: true },
        },
        required: ["ok"],
        additionalProperties: false,
      },
    },
    apply: {
      input: {
        type: "object",
        properties: {
          action,
          precondition: {
            type: "object",
            properties: {
              action,
              projectRoot: { type: "string" },
              token: { type: "string" },
            },
            required: ["action", "projectRoot", "token"],
            additionalProperties: false,
          },
        },
        required: ["action", "precondition"],
        additionalProperties: false,
      },
      output: {
        type: "object",
        properties: {
          ok: { type: "boolean" },
          applied: { type: "boolean" },
          stale: { type: "boolean" },
          result: { type: "object", additionalProperties: true },
          status,
          error: { type: "object", additionalProperties: true },
        },
        required: ["ok", "applied", "stale"],
        additionalProperties: false,
      },
    },

    approvalSync: {
      input: {
        type: "object",
        properties: { sessionId: { type: "string" } },
        required: ["sessionId"],
        additionalProperties: false,
      },
      output: { type: "object", additionalProperties: true },
    },
    approvalAttach: {
      input: {
        type: "object",
        properties: {
          approvalId: { type: "string" },
          formId: { type: "string" },
          sessionId: { type: "string" },
        },
        required: ["approvalId", "formId", "sessionId"],
        additionalProperties: false,
      },
      output: { type: "object", additionalProperties: true },
    },
    approvalInvalidate: {
      input: {
        type: "object",
        properties: { approvalId: { type: "string" }, formId: { type: "string" } },
        required: ["approvalId", "formId"],
        additionalProperties: false,
      },
      output: { type: "object", additionalProperties: true },
    },
    approvalAnswer: {
      input: {
        type: "object",
        properties: {
          approvalId: { type: "string" },
          formId: { type: "string" },
          answer: { type: "string" },
          cancelled: { type: "boolean" },
        },
        required: ["approvalId", "formId"],
        additionalProperties: false,
      },
      output: { type: "object", additionalProperties: true },
    },
  },
  events: {},
})

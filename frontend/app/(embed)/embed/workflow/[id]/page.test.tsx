// @ts-nocheck -- test files run under Bun (bun:test) and are excluded from tsconfig.json; no Bun type definitions are installed.
import { afterEach, expect, mock, test } from "bun:test";
import React from "react";
import { act, create, type ReactTestRenderer } from "../../../../../test-utils/rtl-renderer";

const search = new Map<string, string>();
const postMessage = mock(() => {});
let messageHandler: ((event: MessageEvent) => void) | undefined;
const addEventListener = mock((type: string, handler: (event: MessageEvent) => void) => {
  if (type === "message") messageHandler = handler;
});
Object.assign(globalThis, {
  window: { parent: { postMessage }, addEventListener, removeEventListener: () => {} },
});

mock.module("@/lib/navigation", () => ({
  useParams: () => ({ id: "workflow-1" }),
  useSearchParams: () => ({ get: (key: string) => search.get(key) ?? null }),
}));
mock.module("@/lib/i18n", () => ({ useTranslations: () => (key: string) => key }));
mock.module("@/lib/api/embed", () => ({
  embedApi: {
    getWorkflowInfo: mock(() =>
      Promise.resolve({ id: "workflow-1", name: "Wf", description: null, icon: null, variables: [], embed_config: {} }),
    ),
  },
}));

let lastProps: Record<string, unknown> | undefined;
mock.module("@/app/(chat)/run/[id]/_components/workflow-run-page", () => ({
  WorkflowRunPage: (props: Record<string, unknown>) => {
    lastProps = props;
    return React.createElement("div", { "data-workflow-run-page": "true" });
  },
}));

const { default: EmbedWorkflowPage } = await import("./page");

globalThis.IS_REACT_ACT_ENVIRONMENT = true;
let renderer: ReactTestRenderer | undefined;

afterEach(() => {
  if (renderer) {
    act(() => {
      renderer?.unmount();
    });
    renderer = undefined;
  }
  search.clear();
  postMessage.mockClear();
  messageHandler = undefined;
  lastProps = undefined;
});

async function render() {
  await act(async () => {
    renderer = create(React.createElement(EmbedWorkflowPage));
  });
  return renderer!;
}

test("shows the invalid token state without a token", async () => {
  const view = await render();
  const paragraphs = view.root.findAllByType("p");
  expect(paragraphs.some((node) => node.children.includes("invalidToken"))).toBe(true);
});

test("renders the run page in embed mode with a token", async () => {
  search.set("token", "tok-1");
  const view = await render();
  expect(view.root.findByProps({ "data-workflow-run-page": "true" })).toBeDefined();
  expect(lastProps?.embedMode).toBe(true);
  expect(lastProps?.id).toBe("workflow-1");
  expect(lastProps?.adapter).toBeDefined();
});

test("accepts a token handoff from the declared parent origin", async () => {
  search.set("parentOrigin", "https://host.example");
  const view = await render();
  expect(lastProps).toBeUndefined();
  expect(postMessage).toHaveBeenCalledWith({ type: "clouisle:ready" }, "https://host.example");
  await act(async () => {
    messageHandler!({
      source: window.parent,
      origin: "https://host.example",
      data: { type: "clouisle:token", token: "tok-2" },
    } as MessageEvent);
  });
  expect(view.root.findByProps({ "data-workflow-run-page": "true" })).toBeDefined();
  expect(lastProps?.adapter).toBeDefined();
});

test("ignores a token handoff from any other origin", async () => {
  search.set("parentOrigin", "https://host.example");
  await render();
  await act(async () => {
    messageHandler!({
      source: window.parent,
      origin: "https://evil.example",
      data: { type: "clouisle:token", token: "tok-evil" },
    } as MessageEvent);
  });
  expect(lastProps).toBeUndefined();
});

test("ignores a token handoff when no parent origin is declared", async () => {
  await render();
  await act(async () => {
    messageHandler!({
      source: window.parent,
      origin: "https://host.example",
      data: { type: "clouisle:token", token: "tok-2" },
    } as MessageEvent);
  });
  expect(lastProps).toBeUndefined();
});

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
const removeEventListener = mock(() => {});

Object.assign(globalThis, {
  window: { parent: { postMessage }, addEventListener, removeEventListener },
});

mock.module("@/lib/navigation", () => ({
  useParams: () => ({ id: "agent-1" }),
  useSearchParams: () => ({ get: (key: string) => search.get(key) ?? null }),
}));

let lastPageProps: Record<string, unknown> | undefined;
mock.module("@/app/(chat)/chat/[id]/page", () => ({
  default: (props: Record<string, unknown>) => {
    lastPageProps = props;
    return React.createElement("div", { "data-public-chat-page": "true" });
  },
}));

const stubAdapter = { _stub: true };
mock.module("@/lib/chat/embed-chat-adapter", () => ({
  createEmbedChatAdapter: mock(() => stubAdapter),
}));

const { default: EmbedAgentPage } = await import("./page");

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
  addEventListener.mockClear();
  messageHandler = undefined;
  lastPageProps = undefined;
});

async function render() {
  await act(async () => {
    renderer = create(React.createElement(EmbedAgentPage));
  });
  return renderer!;
}

test("renders PublicChatPage in embed mode with a token", async () => {
  search.set("token", "tok-1");
  const view = await render();
  expect(view.root.findByProps({ "data-public-chat-page": "true" })).toBeDefined();
  expect(lastPageProps?.embedMode).toBe(true);
  expect(lastPageProps?.agentId).toBe("agent-1");
  expect(lastPageProps?.adapter).toBe(stubAdapter);
});

test("passes bubble mode through", async () => {
  search.set("token", "tok-1");
  search.set("mode", "bubble");
  await render();
  expect(lastPageProps?.mode).toBe("bubble");
});

test("notifies parent window on mount", async () => {
  search.set("token", "tok-1");
  await render();
  expect(postMessage).toHaveBeenCalledWith({ type: "clouisle:ready" }, "*");
});

test("shows spinner without a token", async () => {
  const view = await render();
  expect(lastPageProps).toBeUndefined();
  expect(view.root.findAllByType("div").length).toBeGreaterThan(0);
});

test("wires onConversationChange to parent postMessage", async () => {
  search.set("token", "tok-1");
  await render();
  (lastPageProps!.onConversationChange as (id: string) => void)("conv-42");
  expect(postMessage).toHaveBeenCalledWith({ type: "clouisle:conversation", conversationId: "conv-42" }, "*");
});

test("wires onClose to parent postMessage", async () => {
  search.set("token", "tok-1");
  await render();
  (lastPageProps!.onClose as () => void)();
  expect(postMessage).toHaveBeenCalledWith({ type: "clouisle:close" }, "*");
});

test("targets the declared parent origin for parent messages", async () => {
  search.set("token", "tok-1");
  search.set("parentOrigin", "https://host.example");
  await render();
  expect(postMessage).toHaveBeenCalledWith({ type: "clouisle:ready" }, "https://host.example");
  (lastPageProps!.onConversationChange as (id: string) => void)("conv-1");
  expect(postMessage).toHaveBeenCalledWith(
    { type: "clouisle:conversation", conversationId: "conv-1" },
    "https://host.example",
  );
  (lastPageProps!.onClose as () => void)();
  expect(postMessage).toHaveBeenCalledWith({ type: "clouisle:close" }, "https://host.example");
});

test("accepts a token handoff from the declared parent origin", async () => {
  search.set("parentOrigin", "https://host.example");
  await render();
  expect(lastPageProps).toBeUndefined();
  await act(async () => {
    messageHandler!({
      source: window.parent,
      origin: "https://host.example",
      data: { type: "clouisle:token", token: "tok-2" },
    } as MessageEvent);
  });
  expect(lastPageProps).toBeDefined();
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
  expect(lastPageProps).toBeUndefined();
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
  expect(lastPageProps).toBeUndefined();
});

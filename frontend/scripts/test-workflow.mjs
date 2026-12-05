import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import vm from "node:vm";
import { fileURLToPath } from "node:url";
import ts from "typescript";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");

// Exercise hook lifetimes with a tiny deterministic React adapter, without a DOM or model calls.
function mount(file, exportName, props, request, globals = {}) {
  const values = [];
  const effects = [];
  let cursor = 0;
  let pending = [];
  const react = {
    useState(initial) {
      const index = cursor++;
      if (!(index in values))
        values[index] = typeof initial === "function" ? initial() : initial;
      return [
        values[index],
        (value) => {
          values[index] =
            typeof value === "function" ? value(values[index]) : value;
        },
      ];
    },
    useRef(value) {
      const index = cursor++;
      if (!(index in values)) values[index] = { current: value };
      return values[index];
    },
    useEffect(callback, dependencies) {
      const index = cursor++;
      const old = effects[index];
      if (
        !old ||
        dependencies.some((value, offset) => value !== old.dependencies[offset])
      ) {
        pending.push(() => {
          old?.cleanup?.();
          effects[index] = { dependencies, cleanup: callback() };
        });
      }
    },
    useEffectEvent(callback) {
      const ref = react.useRef(callback);
      ref.current = callback;
      return (...args) => ref.current(...args);
    },
    useCallback(callback, dependencies) {
      const ref = react.useRef();
      if (
        !ref.current ||
        dependencies.some(
          (value, index) => value !== ref.current.dependencies[index],
        )
      ) {
        ref.current = { callback, dependencies };
      }
      return ref.current.callback;
    },
  };
  const module = { exports: {} };
  const code = ts.transpileModule(
    fs.readFileSync(path.join(root, "src", file), "utf8"),
    {
      compilerOptions: {
        module: ts.ModuleKind.CommonJS,
        target: ts.ScriptTarget.ES2022,
      },
    },
  ).outputText;
  vm.runInNewContext(
    code,
    {
      module,
      exports: module.exports,
      require(name) {
        if (name === "react") return react;
        if (name.endsWith("useWorkspaceDirectory"))
          return { workspaceRequest: request };
        if (name.endsWith("taskEvents"))
          return {
            running: (task) => ["queued", "running"].includes(task.status),
          };
        if (name.endsWith("useTaskStream"))
          return {
            useTaskStream: () => ({ eventHistory: {}, resumeTask() {} }),
          };
        if (name.endsWith("usePreview")) return {};
        if (name.endsWith("/api"))
          return {
            json: (method, body) => ({ method, body: JSON.stringify(body) }),
          };
        throw new Error(`Unexpected dependency ${name}`);
      },
      AbortController,
      Error,
      DOMException,
      File,
      FormData,
      crypto,
      setTimeout,
      clearTimeout,
      ...globals,
    },
    { filename: file },
  );
  return {
    exports: module.exports,
    render(nextProps = props) {
      props = nextProps;
      cursor = 0;
      pending = [];
      const result = module.exports[exportName](...props);
      pending.forEach((effect) => effect());
      return result;
    },
    unmount() {
      effects.forEach((effect) => effect?.cleanup?.());
    },
  };
}

const scope = () => ({
  id: "workspace",
  base: "/api/workspaces/workspace",
  signal: new AbortController().signal,
});
const settle = async () => {
  await Promise.resolve();
  await Promise.resolve();
};

test("all artifact surfaces share one save and repeated underline slots retain separate identities", async () => {
  const requests = [];
  const published = [];
  let complete;
  const hook = mount(
    "preview/useArtifactEditing.ts",
    "useArtifactDrafts",
    [scope(), (artifact) => published.push(artifact)],
    async (_, url, request) => {
      requests.push({ url, body: JSON.parse(request.body) });
      return await new Promise((resolve) => {
        complete = resolve;
      });
    },
  );
  const card = hook.render();
  const key = hook.exports.artifactEditKey;
  card.update("v1", (draft) => ({
    ...draft,
    edits: new Map([
      [
        key({ address: "paragraph:0", placeholder: "________", slot_index: 0 }),
        "Alice",
      ],
      [
        key({ address: "paragraph:0", placeholder: "________", slot_index: 1 }),
        "002041",
      ],
    ]),
  }));
  const preview = hook.render();
  assert.equal(card.hasDraft("v1"), true);
  const one = card.save("v1");
  const two = preview.save("v1");
  assert.equal(one, two);
  assert.equal(requests.length, 1);
  assert.deepEqual(
    requests[0].body.edits.map(({ slot_index, value }) => [slot_index, value]),
    [
      [0, "Alice"],
      [1, "002041"],
    ],
  );
  complete({
    id: "v2",
    name: "Form.docx",
    report: { parent_artifact_id: "v1" },
    versions: [],
  });
  assert.equal((await one).id, "v2");
  assert.equal(card.hasDraft("v1"), false);
  assert.equal(published[0].id, "v2");
  hook.unmount();
});

test("failed artifact save retains the shared draft and never publishes an old version", async () => {
  const published = [];
  const hook = mount(
    "preview/useArtifactEditing.ts",
    "useArtifactDrafts",
    [scope(), (artifact) => published.push(artifact)],
    async () => {
      throw new Error("write validation failed");
    },
  );
  let drafts = hook.render();
  drafts.update("v1", (draft) => ({
    ...draft,
    edits: new Map([["Sheet!A1", "123"]]),
  }));
  await assert.rejects(drafts.save("v1"), /write validation failed/);
  drafts = hook.render();
  assert.equal(drafts.hasDraft("v1"), true);
  assert.equal(drafts.drafts.get("v1").edits.get("Sheet!A1"), "123");
  assert.equal(drafts.errors.get("v1"), "write validation failed");
  assert.equal(published.length, 0);
  hook.unmount();
});

test("a background task remains subscribed after switching conversations and refreshes at completion", async () => {
  const streams = [];
  class EventSource {
    listeners = new Map();
    closed = false;
    constructor(url) {
      this.url = url;
      streams.push(this);
    }
    addEventListener(type, callback) {
      this.listeners.set(type, callback);
    }
    close() {
      this.closed = true;
    }
    emit(type, data) {
      this.listeners.get(type)?.({ data: JSON.stringify(data) });
    }
  }
  let refreshes = 0;
  let reads = 0;
  const options = {
    scope: scope(),
    latestTask: { id: "A", status: "running" },
    onTask() {},
    onRunning() {},
    refreshResources: async () => {
      refreshes++;
    },
    fail(error) {
      throw error;
    },
  };
  const hook = mount(
    "conversation/useTaskStream.ts",
    "useTaskStream",
    [options],
    async (_, url) => {
      assert.equal(url, "/tasks");
      reads++;
      return [];
    },
    { EventSource },
  );
  hook.render();
  await settle();
  hook.render([{ ...options, latestTask: undefined }]);
  assert.equal(streams.length, 1);
  assert.equal(streams[0].closed, false);
  streams[0].emit("task", { id: "A", status: "completed" });
  assert.equal(streams[0].closed, true);
  assert.equal(refreshes, 1);
  assert.equal(reads, 1);
  hook.unmount();
});

test("workspace startup restores running tasks and closes subscriptions on unmount", async () => {
  const streams = [];
  class EventSource {
    closed = false;
    constructor(url) {
      this.url = url;
      streams.push(this);
    }
    addEventListener() {}
    close() {
      this.closed = true;
    }
  }
  const options = {
    scope: scope(),
    onTask() {},
    onRunning() {},
    refreshResources: async () => {},
    fail(error) {
      throw error;
    },
  };
  const hook = mount(
    "conversation/useTaskStream.ts",
    "useTaskStream",
    [options],
    async () => [
      { id: "running", status: "running" },
      { id: "done", status: "completed" },
    ],
    { EventSource },
  );
  hook.render();
  await settle();
  assert.equal(streams.length, 1);
  assert.match(streams[0].url, /tasks\/running\/stream/);
  hook.unmount();
  assert.equal(streams[0].closed, true);
});

test("upload retry reuses the operation ID after the server saved a lost response", async () => {
  const ids = [];
  const options = {
    scope: scope(),
    refresh: async () => {},
    fail(error) {
      throw error;
    },
    setError() {},
    setNotice() {},
    onTemplateUpload() {},
    onDefaultTemplate() {},
    onDeleteDocument() {},
  };
  const hook = mount(
    "library/useLibraryActions.ts",
    "useLibraryActions",
    [options],
    async (_, url, request) => {
      assert.equal(url, "/documents");
      ids.push(request.body.get("operation_id"));
      if (ids.length === 1) throw new Error("response lost");
      return { id: "already-saved" };
    },
  );
  let actions = hook.render();
  await actions.upload([new File(["test content"], "sample.txt")], "source");
  actions = hook.render();
  assert.equal(actions.batch.items[0].status, "failed");
  await actions.retryUpload();
  actions = hook.render();
  assert.ok(ids[0]);
  assert.equal(ids[1], ids[0]);
  assert.equal(actions.batch, null);
  hook.unmount();
});

test("supplement carries selected artifact and conversation and preserves its upload operation on retry", async () => {
  const ids = [];
  let saved;
  const artifact = {
    id: "selected-version",
    name: "same-name.txt",
    conversation_id: "origin",
    report: { missing: ["date"] },
  };
  const args = [
    scope(),
    [],
    async () => {},
    (...values) => {
      saved = values;
    },
  ];
  const hook = mount(
    "preview/useSupplement.ts",
    "useSupplement",
    args,
    async (_, url, request) => {
      if (url === "/artifacts/selected-version/conversation") {
        return { id: "origin", title: "来源对话", template_id: null };
      }
      assert.equal(url, "/documents");
      ids.push(request.body.get("operation_id"));
      if (ids.length === 1) throw new Error("response lost");
      return { id: "supplement" };
    },
  );
  let supplement = hook.render();
  supplement.continueArtifact(artifact);
  supplement = hook.render();
  supplement.setSupplementText("date: 2027-01-02");
  supplement = hook.render();
  await supplement.saveSupplement({ preventDefault() {} });
  supplement = hook.render();
  await supplement.saveSupplement({ preventDefault() {} });
  assert.equal(ids[0], ids[1]);
  assert.equal(saved[1].id, "selected-version");
  assert.equal(saved[1].conversation_id, "origin");
  assert.equal(saved[2].id, "origin");
  assert.equal(saved[3].id, "supplement");
  hook.unmount();
});

test("a lost task receipt reuses its operation and loads the completed task without repeating work", async () => {
  const requests = [];
  const completed = {
    id: "task-saved",
    status: "completed",
    artifacts: [{ id: "output" }],
  };
  const options = {
    scope: scope(),
    conversations: [],
    setConversations() {},
    loading: false,
    provider: { configured: true },
    showModelSettings() {},
    fail() {},
    clearError() {},
    notify() {},
    refreshResources: async () => {},
  };
  const local = new Map();
  const hook = mount(
    "conversation/useConversation.ts",
    "useConversation",
    [options],
    async (_, url, request) => {
      if (url === "/conversations")
        return { id: "conversation", title: "New", template_id: null };
      if (url === "/tasks") {
        requests.push(JSON.parse(request.body));
        if (requests.length === 1)
          throw new Error("receipt lost after task completed");
        return completed;
      }
      if (url === "/tasks/task-saved") return completed;
      if (url.endsWith("/title")) return { id: "conversation", title: "New" };
      throw new Error(`Unexpected request ${url}`);
    },
    {
      localStorage: {
        getItem: (key) => local.get(key),
        setItem: (key, value) => local.set(key, value),
        removeItem: (key) => local.delete(key),
      },
    },
  );
  let conversation = hook.render();
  conversation.setDraft("Save 7");
  conversation.setSupplementaryDocuments([
    { id: "selected-doc", name: "same-name.md" },
  ]);
  conversation = hook.render();
  await conversation.send();
  conversation = hook.render();
  await conversation.send();
  conversation = hook.render();
  assert.equal(requests[0].operation_id, requests[1].operation_id);
  assert.equal(requests[1].supplementary_document_ids[0], "selected-doc");
  assert.equal(conversation.tasks.length, 1);
  assert.equal(conversation.tasks[0].artifacts[0].id, "output");
  conversation.setDraft("Save 7");
  conversation = hook.render();
  await conversation.send();
  assert.notEqual(requests[2].operation_id, requests[1].operation_id);
  hook.unmount();
});

test("explicit recovery reopens a terminal task stream with the same ID", async () => {
  const streams = [];
  class EventSource {
    listeners = new Map();
    closed = false;
    constructor(url) {
      this.url = url;
      streams.push(this);
    }
    addEventListener(type, callback) {
      this.listeners.set(type, callback);
    }
    close() {
      this.closed = true;
    }
    emit(type, data) {
      this.listeners.get(type)?.({ data: JSON.stringify(data) });
    }
  }
  const options = {
    scope: scope(),
    latestTask: { id: "recover", status: "running" },
    onTask() {},
    onRunning() {},
    refreshResources: async () => {},
    fail(error) {
      throw error;
    },
  };
  const hook = mount(
    "conversation/useTaskStream.ts",
    "useTaskStream",
    [options],
    async () => [],
    { EventSource },
  );
  let stream = hook.render();
  await settle();
  streams[0].emit("task", { id: "recover", status: "recovery_failed" });
  assert.equal(streams[0].closed, true);
  stream = hook.render([
    { ...options, latestTask: { id: "recover", status: "recovery_failed" } },
  ]);
  stream.resumeTask({ id: "recover", status: "running" });
  assert.equal(streams.length, 2);
  assert.match(streams[1].url, /tasks\/recover\/stream/);
  streams[1].emit("task", { id: "recover", status: "failed" });
  assert.equal(streams[1].closed, true);
  hook.unmount();
});

test("supplement resolves a server conversation before uploading and preserves input on failure", async () => {
  const requests = [];
  let saved = false;
  const artifact = {
    id: "deleted-version",
    name: "missing.txt",
    report: { missing: ["date"] },
  };
  const hook = mount(
    "preview/useSupplement.ts",
    "useSupplement",
    [
      scope(),
      [],
      async () => {},
      () => {
        saved = true;
      },
    ],
    async (_, url) => {
      requests.push(url);
      throw new Error("来源生成文件已不存在");
    },
  );
  let supplement = hook.render();
  supplement.continueArtifact(artifact);
  supplement = hook.render();
  supplement.setSupplementText("date: 2027-01-02");
  supplement = hook.render();
  await supplement.saveSupplement({ preventDefault() {} });
  supplement = hook.render();
  assert.deepEqual(requests, ["/artifacts/deleted-version/conversation"]);
  assert.equal(saved, false);
  assert.equal(supplement.supplementText, "date: 2027-01-02");
  assert.match(supplement.supplementError, /来源生成文件已不存在/);
  hook.unmount();
});

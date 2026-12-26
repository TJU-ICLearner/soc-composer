const Module = require("node:module");
const path = require("node:path");
const { pathToFileURL } = require("node:url");

class Position {
  constructor(line, character) {
    Object.assign(this, { line, character });
  }
}

class Range {
  constructor(startLine, startCharacter, endLine, endCharacter) {
    if (startLine instanceof Position) {
      Object.assign(this, { start: startLine, end: startCharacter });
      return;
    }
    this.start = new Position(startLine, startCharacter);
    this.end = new Position(endLine, endCharacter);
  }
}

class Diagnostic {
  constructor(range, message, severity) {
    Object.assign(this, { range, message, severity });
  }
}

class CodeAction {
  constructor(title, kind) {
    Object.assign(this, { title, kind });
  }
}

class TreeItem {
  constructor(label, collapsibleState) {
    Object.assign(this, { label, collapsibleState });
  }
}

class ThemeIcon {
  constructor(id) {
    this.id = id;
  }
}

class EventEmitter {
  listeners = new Set();
  event = (listener) => {
    this.listeners.add(listener);
    return { dispose: () => this.listeners.delete(listener) };
  };
  fire(value) { for (const listener of this.listeners) listener(value); }
  dispose() { this.listeners.clear(); }
}

const diagnosticsByUri = new Map();
const collections = new Set();
function createDiagnosticCollection() {
  const entries = new Map();
  collections.add(entries);
  const refresh = (path) => {
    const values = [...collections].flatMap((collection) => collection.get(path) ?? []);
    if (values.length) diagnosticsByUri.set(path, values);
    else diagnosticsByUri.delete(path);
  };
  const collection = {
    clear() {
      for (const path of [...entries.keys()]) {
        entries.delete(path);
        refresh(path);
      }
    },
    delete(uri) {
      entries.delete(uri.fsPath);
      refresh(uri.fsPath);
    },
    set(entriesOrUri, diagnostics) {
      const group = Array.isArray(entriesOrUri) ? entriesOrUri : [[entriesOrUri, diagnostics]];
      for (const [uri, values] of group) {
        entries.set(uri.fsPath, values);
        refresh(uri.fsPath);
      }
    },
    dispose() {
      collection.clear();
      collections.delete(entries);
    },
  };
  return collection;
}

class CancellationTokenSource {
  emitter = new EventEmitter();
  token = { isCancellationRequested: false, onCancellationRequested: this.emitter.event };
  cancel() {
    if (this.token.isCancellationRequested) return;
    this.token.isCancellationRequested = true;
    this.emitter.fire();
  }
  dispose() { this.emitter.dispose(); }
}
const contentProviders = new Map();

const vscode = {
  CodeAction, CodeActionKind: { QuickFix: "quickfix" },
  Diagnostic, DiagnosticSeverity: { Error: 0, Warning: 1, Information: 2 },
  EventEmitter, CancellationTokenSource, Position, Range, ThemeIcon, TreeItem,
  ConfigurationTarget: { Global: 1, Workspace: 2, WorkspaceFolder: 3 },
  ProgressLocation: { Notification: 15 },
  TreeItemCollapsibleState: { None: 0, Collapsed: 1, Expanded: 2 },
  Uri: {
    file: (value) => ({ scheme: "file", fsPath: path.resolve(value), toString: () => pathToFileURL(value).toString() }),
    from: ({ scheme, path }) => ({ scheme, path, fsPath: path, toString: () => `${scheme}:${path}` }),
  },
  languages: { createDiagnosticCollection },
  commands: { executeCommand: async () => undefined },
  env: { openExternal: async () => true },
  workspace: {
    textDocuments: [],
    registerTextDocumentContentProvider(scheme, provider) {
      contentProviders.set(scheme, provider);
      return { dispose: () => contentProviders.delete(scheme) };
    },
  },
};

function requireWithVscode(modulePath) {
  const load = Module._load;
  Module._load = function (specifier, ...args) {
    return specifier === "vscode" ? vscode : load.call(this, specifier, ...args);
  };
  try {
    return require(modulePath);
  } finally {
    Module._load = load;
  }
}

module.exports = { vscode, diagnosticsByUri, contentProviders, requireWithVscode };

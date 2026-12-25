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
  fire() {}
  dispose() {}
}

const diagnosticsByUri = new Map();
const collection = {
  clear() {
    diagnosticsByUri.clear();
  },
  set(entriesOrUri, diagnostics) {
    const entries = Array.isArray(entriesOrUri) ? entriesOrUri : [[entriesOrUri, diagnostics]];
    for (const [uri, values] of entries) {
      diagnosticsByUri.set(uri.fsPath, values);
    }
  },
  dispose() {
    diagnosticsByUri.clear();
  },
};

const vscode = {
  CodeAction, CodeActionKind: { QuickFix: "quickfix" },
  Diagnostic, DiagnosticSeverity: { Error: 0, Warning: 1, Information: 2 },
  EventEmitter, Position, Range, ThemeIcon, TreeItem,
  TreeItemCollapsibleState: { None: 0, Collapsed: 1, Expanded: 2 },
  Uri: { file: (value) => ({ scheme: "file", fsPath: path.resolve(value), toString: () => pathToFileURL(value).toString() }) },
  languages: { createDiagnosticCollection: () => collection },
  workspace: { textDocuments: [] },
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

module.exports = { vscode, diagnosticsByUri, requireWithVscode };

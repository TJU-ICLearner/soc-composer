const assert = require("node:assert/strict");
const { join } = require("node:path");
const { test } = require("node:test");
const { diagnosticsByUri, requireWithVscode, vscode } = require("./vscodeStub");
const { DrcDiagnosticsManager, SocComposerCodeActionProvider } = requireWithVscode("../out/diagnostics");

const root = join(__dirname, "workspace");
const yamlPath = join(root, "soc_top.yaml");
const wrapperPath = join(root, "soc_top.v");
const baseFinding = {
  ruleId: "UNDRIVEN_INPUT", severity: "ERROR", instance: "u_dma", port: "en", endpoint: "u_dma.en",
  net: "", description: "Enable is undriven", rtlFile: "rtl/dma.sv", rtlLine: 9,
  yamlLine: 4, verilogLine: 7, waived: false,
  quickFixes: [
    { id: "tie_off_0", action: "tie_off_0", title: "Tie Input to Zero", endpoint: "u_dma.en" },
    { id: "waive", action: "waive", title: "Add DRC Waiver (UNDRIVEN_INPUT)", endpoint: "u_dma.en", ruleId: "UNDRIVEN_INPUT" },
  ],
};

test("publishes actionable DRC severities and positions on YAML, wrapper, and RTL", (t) => {
  const manager = new DrcDiagnosticsManager();
  t.after(() => manager.dispose());
  const advisory = { ...baseFinding, severity: "WARNING", yamlLine: 5 };
  const waived = { ...baseFinding, waived: true };
  const state = { yamlPath, wrapperPath, drcFindings: [baseFinding, advisory, waived] };
  manager.update(state);
  assert.equal(diagnosticsByUri.has(yamlPath), false);
  assert.equal(diagnosticsByUri.get(wrapperPath)[0].range.start.line, 6);
  assert.equal(diagnosticsByUri.get(join(root, "rtl/dma.sv"))[0].range.start.line, 8);

  vscode.workspace.textDocuments = [{
    uri: vscode.Uri.file(yamlPath), lineCount: 15,
    lineAt: (lineNumber) => ({ lineNumber, firstNonWhitespaceCharacterIndex: 0, text: "example" }),
  }];
  t.after(() => { vscode.workspace.textDocuments = []; });
  manager.update(state);

  const yamlDiagnostics = diagnosticsByUri.get(yamlPath);
  assert.deepEqual(yamlDiagnostics.map(({ range, severity, code, source }) => [range.start.line, severity, code, source]), [
    [3, vscode.DiagnosticSeverity.Error, "UNDRIVEN_INPUT", "SoC Composer"],
    [4, vscode.DiagnosticSeverity.Warning, "UNDRIVEN_INPUT", "SoC Composer"],
  ]);
  assert.equal(manager.getMetadata(vscode.Uri.file(yamlPath), yamlDiagnostics[0]).finding, baseFinding);

  manager.update({ yamlPath, wrapperPath, drcFindings: [] });
  assert.equal(diagnosticsByUri.size, 0);
});

test("offers native actions with their original finding and ignores unrelated diagnostics", (t) => {
  const manager = new DrcDiagnosticsManager();
  t.after(() => manager.dispose());
  const output = {
    ...baseFinding, endpoint: "u_dma.done",
    quickFixes: [{ id: "export_to_top", action: "export_to_top", title: "Export to Wrapper Top Port", endpoint: "u_dma.done" }],
  };
  manager.update({ yamlPath, wrapperPath, drcFindings: [baseFinding, output] });
  const [inputDiagnostic, outputDiagnostic] = diagnosticsByUri.get(wrapperPath);
  const provider = new SocComposerCodeActionProvider(manager);
  const document = { uri: vscode.Uri.file(wrapperPath) };
  const copiedDiagnostic = { ...inputDiagnostic };
  const actions = provider.provideCodeActions(document, undefined, {
    diagnostics: [copiedDiagnostic, outputDiagnostic, { ...inputDiagnostic, source: "another-extension" }],
  });
  assert.deepEqual(actions.map(({ title }) => title), [
    "Tie-off 0", "Add DRC Waiver...", "Locate in IP Canvas", "Export to Wrapper Top Port", "Locate in IP Canvas",
  ]);
  assert.equal(actions[0].kind, vscode.CodeActionKind.QuickFix);
  assert.equal(actions[0].diagnostics[0], copiedDiagnostic);
  assert.deepEqual(actions[0].command.arguments, [{
    projectPath: yamlPath, finding: baseFinding, fix: { ...baseFinding.quickFixes[0], title: "Tie-off 0" },
  }]);
});

test("keeps text parse errors separate from DRC and restricts read-only quick fixes to locate", (t) => {
  const manager = new DrcDiagnosticsManager();
  t.after(() => manager.dispose());
  const yamlUri = vscode.Uri.file(yamlPath);
  const previewUri = vscode.Uri.from({ scheme: "soc-composer-preview", path: "/sess-1/soc_top.v" });
  const ctx = { sessionId: "sess-1", revision: 2, instancePath: [] };
  const finding = { ...baseFinding, id: "finding-1" };

  manager.showTextError(yamlUri, "Line 3: bad yaml", 3);
  manager.update({ yamlPath, wrapperPath, drcFindings: [finding] }, ctx, { wrapperUri: previewUri, editable: false });
  assert.equal(diagnosticsByUri.get(yamlPath)[0].message, "Line 3: bad yaml");

  const previewDiagnostics = diagnosticsByUri.get(previewUri.fsPath);
  assert.equal(previewDiagnostics.length, 1);
  const provider = new SocComposerCodeActionProvider(manager);
  const actions = provider.provideCodeActions({ uri: previewUri }, undefined, { diagnostics: previewDiagnostics });
  assert.deepEqual(actions.map((action) => action.title), ["Locate in IP Canvas"]);
  assert.deepEqual(actions[0].command.arguments[0].ctx, ctx);
  assert.equal(actions[0].command.arguments[0].findingId, "finding-1");

  manager.clearTextError(yamlUri);
  assert.equal(diagnosticsByUri.has(yamlPath), false);
  assert.equal(diagnosticsByUri.get(previewUri.fsPath).length, 1);
});

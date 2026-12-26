import { dirname, resolve } from "node:path";
import * as vscode from "vscode";
import type { CanvasState, DrcFinding, QuickFix, SessionContext } from "./types";

const SOURCE = "SoC Composer";
export const APPLY_QUICK_FIX = "socComposer.applyQuickFix";

export interface QuickFixRequest {
  projectPath: string;
  finding: DrcFinding;
  fix: QuickFix | { action: "locate"; title: string };
  ctx?: SessionContext;
  findingId?: string;
}

interface DiagnosticMetadata {
  projectPath: string;
  finding: DrcFinding;
  ctx?: SessionContext;
  findingId?: string;
  editable?: boolean;
}

function diagnosticKey(uri: vscode.Uri, diagnostic: vscode.Diagnostic): string {
  const { start, end } = diagnostic.range;
  return JSON.stringify([uri.toString(), diagnostic.code, diagnostic.message, start.line, start.character, end.line, end.character]);
}

export function mapSeverity(severity: DrcFinding["severity"]): vscode.DiagnosticSeverity {
  switch (severity) {
    case "ERROR": return vscode.DiagnosticSeverity.Error;
    case "WARNING": return vscode.DiagnosticSeverity.Warning;
    case "INFO": return vscode.DiagnosticSeverity.Information;
  }
}

export function quickFixesFor(finding: DrcFinding): QuickFixRequest["fix"][] {
  return [
    ...finding.quickFixes.map((fix) => {
      const title = fix.action === "tie_off_0" ? "Tie-off 0" : fix.action === "waive" ? "Add DRC Waiver..." : fix.title;
      return { ...fix, title };
    }),
    { action: "locate", title: "Locate in IP Canvas" },
  ];
}

function lineRange(uri: vscode.Uri, line: number): vscode.Range {
  const index = Math.max(0, line - 1);
  const document = vscode.workspace.textDocuments.find((open) => open.uri.toString() === uri.toString());
  if (document) {
    const textLine = document.lineAt(Math.min(index, document.lineCount - 1));
    return new vscode.Range(textLine.lineNumber, textLine.firstNonWhitespaceCharacterIndex, textLine.lineNumber, textLine.text.length);
  }
  return new vscode.Range(index, 0, index, 1);
}

export class DrcDiagnosticsManager implements vscode.Disposable {
  private readonly collection = vscode.languages.createDiagnosticCollection(SOURCE);
  private readonly text = vscode.languages.createDiagnosticCollection(`${SOURCE} Spec`);
  private diagnostics = new WeakMap<vscode.Diagnostic, DiagnosticMetadata>();
  private readonly metadataByKey = new Map<string, DiagnosticMetadata>();

  update(state: CanvasState, ctx?: SessionContext, options?: {
    wrapperUri?: vscode.Uri; yamlUri?: vscode.Uri; editable: boolean;
  }): void {
    this.clearDrc();
    const groups = new Map<string, [vscode.Uri, vscode.Diagnostic[]]>();
    const projectUri = options?.yamlUri ?? vscode.Uri.file(state.yamlPath);
    const wrapperUri = options?.wrapperUri ?? (state.wrapperPath ? vscode.Uri.file(state.wrapperPath) : undefined);
    const yamlOpen = vscode.workspace.textDocuments.some((document) => document.uri.toString() === projectUri.toString());
    const add = (uri: vscode.Uri, line: number, finding: DrcFinding, severity: vscode.DiagnosticSeverity) => {
      const message = finding.endpoint && !finding.description.includes(finding.endpoint)
        ? `${finding.description} (${finding.endpoint})` : finding.description;
      const diagnostic = new vscode.Diagnostic(lineRange(uri, line), message, severity);
      diagnostic.code = finding.ruleId;
      diagnostic.source = SOURCE;
      const metadata = { projectPath: state.yamlPath, finding,
        ...(ctx && { ctx, editable: options?.editable, ...(finding.id && { findingId: finding.id }) }) };
      this.diagnostics.set(diagnostic, metadata);
      this.metadataByKey.set(diagnosticKey(uri, diagnostic), metadata);
      const key = uri.toString();
      let group = groups.get(key);
      if (!group) {
        group = [uri, []];
        groups.set(key, group);
      }
      group[1].push(diagnostic);
    };

    for (const finding of state.drcFindings) {
      if (finding.waived) {
        continue;
      }
      const severity = mapSeverity(finding.severity);
      const wrapperLine = finding.verilogLine || state.designHierarchy?.wrapperLine || 1;
      if (wrapperUri) {
        add(wrapperUri, wrapperLine, finding, severity);
      }
      if (yamlOpen) {
        add(projectUri, finding.yamlLine || 1, finding, severity);
      }
      if (finding.rtlFile && finding.rtlLine) {
        const source = vscode.Uri.file(resolve(dirname(state.yamlPath), finding.rtlFile));
        if (source.fsPath !== state.wrapperPath || finding.rtlLine !== wrapperLine) {
          add(source, finding.rtlLine, finding, severity);
        }
      }
    }
    this.collection.set([...groups.values()]);
  }

  showTextError(uri: vscode.Uri, message: string, line: number): void {
    const diagnostic = new vscode.Diagnostic(lineRange(uri, line), message, vscode.DiagnosticSeverity.Error);
    diagnostic.source = `${SOURCE} Spec`;
    this.text.set(uri, [diagnostic]);
  }

  clearTextError(uri: vscode.Uri): void {
    this.text.delete(uri);
  }

  getMetadata(uri: vscode.Uri, diagnostic: vscode.Diagnostic): DiagnosticMetadata | undefined {
    return this.diagnostics.get(diagnostic) ?? this.metadataByKey.get(diagnosticKey(uri, diagnostic));
  }

  clear(): void {
    this.clearDrc();
    this.text.clear();
  }

  private clearDrc(): void {
    this.collection.clear();
    this.metadataByKey.clear();
    this.diagnostics = new WeakMap();
  }

  dispose(): void {
    this.collection.dispose();
    this.text.dispose();
  }
}

export class SocComposerCodeActionProvider implements vscode.CodeActionProvider {
  static readonly metadata = { providedCodeActionKinds: [vscode.CodeActionKind.QuickFix] };

  constructor(private readonly diagnostics: DrcDiagnosticsManager) {}

  provideCodeActions(
    document: vscode.TextDocument,
    _range: vscode.Range | vscode.Selection,
    context: vscode.CodeActionContext,
  ): vscode.CodeAction[] {
    return context.diagnostics.flatMap((diagnostic) => {
      if (diagnostic.source !== SOURCE) {
        return [];
      }
      const metadata = this.diagnostics.getMetadata(document.uri, diagnostic);
      if (!metadata) {
        return [];
      }
      return quickFixesFor(metadata.finding).filter((fix) => metadata.editable !== false || fix.action === "locate").map((fix) => {
        const action = new vscode.CodeAction(fix.title, vscode.CodeActionKind.QuickFix);
        action.diagnostics = [diagnostic];
        const { editable, ...target } = metadata;
        const request: QuickFixRequest = { ...target, fix };
        action.command = { command: APPLY_QUICK_FIX, title: fix.title, arguments: [request] };
        return action;
      });
    });
  }
}

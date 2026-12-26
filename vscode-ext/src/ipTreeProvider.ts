import { basename, dirname, relative, resolve } from "node:path";
import * as vscode from "vscode";
import type { DesignHierarchy, HierarchyNode, IpTreeEntry, Issue, Language, SessionContext, WorkspaceScanResult } from "./types";

export class IpTreeItem extends vscode.TreeItem {
  constructor(
    label: string,
    readonly children: IpTreeItem[],
    readonly topModule?: string,
    readonly instancePath?: string[],
    readonly instanceName?: string,
    readonly ctx?: SessionContext,
    readonly packageId?: string,
  ) {
    super(label, children.length ? vscode.TreeItemCollapsibleState.Collapsed : vscode.TreeItemCollapsibleState.None);
  }
}

export const OPEN_TREE_FILE = "socComposer.openTreeFile";
export const REVEAL_RTL_SOURCE = "socComposer.revealRtlSource";

function sourceCommand(path: string, line: number, language: Language, wrapperLine?: number, uri?: vscode.Uri): vscode.Command {
  return {
    command: REVEAL_RTL_SOURCE,
    title: language === "zh" ? "跳转到 RTL 源码" : "Go to RTL Source",
    arguments: uri ? [uri, line, wrapperLine] : wrapperLine ? [path, line, wrapperLine] : [path, line],
  };
}

function hierarchyItem(node: HierarchyNode, basePath: string, id: string, language: Language, instancePath?: string[], ctx?: SessionContext): IpTreeItem {
  const children = node.children.map((child) => hierarchyItem(child, basePath, `${id}/${child.instance}`, language,
    instancePath && [...instancePath, child.instance], ctx));
  const item = new IpTreeItem(`${node.instance} : ${node.module}`, children, undefined, instancePath, undefined, ctx);
  item.id = id;
  item.contextValue = instancePath && children.length ? "rtlHierarchyContainer" : "rtlHierarchyNode";
  item.iconPath = new vscode.ThemeIcon("symbol-module");
  if (node.isBlackbox) {
    item.description = language === "zh" ? "黑盒" : "Blackbox";
  }
  if (node.sourceFile && node.sourceLine > 0) {
    item.command = sourceCommand(resolve(basePath, node.sourceFile), node.sourceLine, language);
  }
  return item;
}

interface TreeSourceOptions {
  wrapperUri?: vscode.Uri;
  issues?: Issue[];
  editable?: boolean;
}
function buildDesignTree(
  design: DesignHierarchy, entries: IpTreeEntry[], projectPath: string, language: Language,
  ctx?: SessionContext, options?: TreeSourceOptions,
): IpTreeItem[] {
  const basePath = dirname(projectPath);
  const wrapper = resolve(basePath, design.wrapperFile);
  const prefix = `${ctx?.sessionId ?? projectPath}#design/${ctx?.instancePath.join("/") ?? ""}`;
  const parentPath = ctx?.instancePath ?? [];
  const zh = language === "zh";
  const directions = { INPUT: "▶", OUTPUT: "◀", INOUT: "◆" };
  const ports = new IpTreeItem(`${zh ? "顶层端口" : "Top Ports"} (${design.topPorts.length})`, design.topPorts.map((port) => {
    const range = port.range || (port.width && port.width > 1 ? `[${port.width - 1}:0]` : "");
    const item = new IpTreeItem(`${directions[port.direction]} ${port.name}${range ? ` ${range}` : ""}`, []);
    item.id = `${prefix}/port/${port.endpoint}`;
    if (port.verilogLine > 0) {
      item.command = sourceCommand(wrapper, port.verilogLine, language, undefined, options?.wrapperUri);
    }
    return item;
  }));
  ports.id = `${prefix}/ports`;
  ports.iconPath = new vscode.ThemeIcon("symbol-interface");

  const instances = design.instances.map((instance) => {
    const id = `${prefix}/instance/${instance.instance}`;
    const children = instance.children.map((child) => hierarchyItem(child, basePath, `${id}/${child.instance}`, language,
      [...parentPath, instance.instance, child.instance], ctx));
    const item = new IpTreeItem(`${instance.instance} : ${instance.module}`, children, undefined, [...parentPath, instance.instance], instance.instance, ctx);
    item.id = id;
    item.contextValue = options?.editable === false
      ? (children.length ? "rtlHierarchyContainer" : "rtlHierarchyNode")
      : (children.length ? "hierarchyContainer" : "hierarchyNode");
    item.iconPath = new vscode.ThemeIcon("symbol-class");
    item.description = Object.entries(instance.params).map(([name, value]) => `${name}=${value}`).join(", ") || instance.ipPackage;
    if (instance.sourceFile && instance.sourceLine > 0) {
      item.command = sourceCommand(resolve(basePath, instance.sourceFile), instance.sourceLine, language, instance.wrapperLine);
    } else if (instance.wrapperLine > 0) {
      item.command = sourceCommand(wrapper, instance.wrapperLine, language, instance.wrapperLine, options?.wrapperUri);
    }
    return item;
  });
  const top = new IpTreeItem(design.topModule, [ports, ...instances]);
  top.id = prefix;
  top.collapsibleState = vscode.TreeItemCollapsibleState.Expanded;
  top.iconPath = new vscode.ThemeIcon("circuit-board");
  top.description = `${zh ? "顶层封装" : "Top Wrapper"} · ${instances.length} IPs`;
  if (design.wrapperLine > 0) {
    top.command = sourceCommand(wrapper, design.wrapperLine, language, undefined, options?.wrapperUri);
  }

  const library = new IpTreeItem(zh ? "IP 库" : "IP Library", buildIpTree(entries, basePath, language, ctx, options?.editable));
  library.id = `${projectPath}#library`;
  library.iconPath = new vscode.ThemeIcon("library");
  if (entries.some((entry) => !entry.inCanvas)) {
    library.collapsibleState = vscode.TreeItemCollapsibleState.Expanded;
  }
  const children = [top, library];
  const issues = options?.issues ?? [];
  if (issues.length) {
    const unresolved = new IpTreeItem(zh ? "未解析项" : "Unresolved Issues", issues.map((issue) => {
      const item = new IpTreeItem(issue.message, []);
      if (issue.path && issue.line) item.command = sourceCommand(resolve(basePath, issue.path), issue.line, language);
      item.iconPath = new vscode.ThemeIcon(issue.severity === "error" ? "error" : "info");
      return item;
    }));
    unresolved.id = `${prefix}/issues`;
    children.push(unresolved);
  }
  return children;
}

export function buildIpTree(
  entries: IpTreeEntry[], basePath: string, language: Language, ctx?: SessionContext, editable = true,
): IpTreeItem[] {
  return entries.map((entry) => {
    const children = entry.hierarchy.map((node) => hierarchyItem(node, basePath, `${entry.id}/${node.instance}`, language));
    const item = new IpTreeItem(entry.label, children, entry.topModule, undefined, undefined, ctx, entry.id);
    item.id = ctx ? JSON.stringify([ctx.sessionId, ctx.instancePath, entry.id]) : entry.id;
    const top = language === "zh" ? "IP 顶层" : "IP Top";
    const placement = entry.inCanvas ? (language === "zh" ? "已加入画布" : "IN CANVAS")
      : (language === "zh" ? "未放置" : "Unplaced");
    item.description = [entry.topModule ? `${top}: ${entry.topModule}` : "", placement]
      .filter(Boolean).join(" · ");
    item.contextValue = editable ? "ipPackage" : "ipPackageReadonly";
    item.iconPath = new vscode.ThemeIcon("package");
    item.tooltip = entry.sourcePath;
    return item;
  });
}

export class IpTreeProvider implements vscode.TreeDataProvider<IpTreeItem>, vscode.Disposable {
  private readonly change = new vscode.EventEmitter<IpTreeItem | undefined>();
  readonly onDidChangeTreeData = this.change.event;
  private project?: IpTreeItem[];
  private projectSource?: { entries: IpTreeEntry[]; path: string; design?: DesignHierarchy; ctx?: SessionContext; options?: TreeSourceOptions };
  private language: Language = "en";
  private workspaceItems: IpTreeItem[] = [];

  setWorkspace(workspace: WorkspaceScanResult, root: string): void {
    const files = [...new Set([...workspace.projects, ...workspace.filelists])];
    this.workspaceItems = files.map((file) => {
      const path = resolve(root, file);
      const item = new IpTreeItem(basename(path), []);
      item.id = path;
      item.resourceUri = vscode.Uri.file(path);
      item.command = { command: OPEN_TREE_FILE, title: "Open Workspace File", arguments: [item.resourceUri] };
      item.contextValue = "workspaceFile";
      if (dirname(path) !== root) {
        item.description = relative(root, dirname(path));
      }
      return item;
    });
    this.change.fire(undefined);
  }

  setProject(entries?: IpTreeEntry[], projectPath?: string, design?: DesignHierarchy, ctx?: SessionContext,
    options?: TreeSourceOptions): void {
    this.projectSource = entries && projectPath ? { entries, path: projectPath, design, ctx, options } : undefined;
    this.project = this.projectSource
      ? design ? buildDesignTree(design, this.projectSource.entries, this.projectSource.path, this.language, ctx, options)
        : buildIpTree(this.projectSource.entries, dirname(this.projectSource.path), this.language, ctx, options?.editable)
      : undefined;
    this.change.fire(undefined);
  }

  setLanguage(language: Language): void {
    if (this.language === language) return;
    this.language = language;
    this.setProject(this.projectSource?.entries, this.projectSource?.path, this.projectSource?.design,
      this.projectSource?.ctx, this.projectSource?.options);
  }

  getTreeItem(item: IpTreeItem): IpTreeItem {
    return item;
  }

  getChildren(item?: IpTreeItem): IpTreeItem[] {
    if (item) return item.children;
    if (!this.project) return this.workspaceItems;
    if (!this.workspaceItems.length) return this.project;
    const workspace = new IpTreeItem(this.language === "zh" ? "工作区" : "Workspace", this.workspaceItems);
    workspace.id = "socComposer.workspace";
    return [...this.project, workspace];
  }

  dispose(): void {
    this.change.dispose();
  }
}

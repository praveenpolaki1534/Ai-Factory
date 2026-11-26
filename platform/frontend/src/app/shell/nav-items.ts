/** Names and icons of the project pages, shared by the sidebar, the station line and ⌘K. */
import {
  BookOpen,
  Bot,
  Building2,
  ChartColumn,
  ClipboardList,
  FileCode,
  FileSearch,
  FlaskConical,
  History,
  KanbanSquare,
  ListChecks,
  ListTree,
  type LucideIcon,
  MonitorPlay,
  Network,
  PackageCheck,
  Palette,
  ScanSearch,
  SquareTerminal,
} from "lucide-react";

import type { ProjectView } from "@/app/shell/current-project";

export interface ViewInfo {
  label: string;
  /** Shorter name for tight spaces (the station line's tabs on small screens). */
  short: string;
  icon: LucideIcon;
}

export const VIEW_INFO: Record<ProjectView, ViewInfo> = {
  office: { label: "Virtual Office", short: "Office", icon: Building2 },
  agents: { label: "Agent Workforce", short: "Agents", icon: Bot },
  files: { label: "Project Files", short: "Files", icon: FileCode },
  analysis: { label: "Source Analysis", short: "Analysis", icon: ScanSearch },
  transformation: { label: "Transformation", short: "Transform", icon: FileSearch },
  knowledge: { label: "Knowledge Base", short: "Knowledge", icon: BookOpen },
  "work-items": { label: "Work Items", short: "Work items", icon: KanbanSquare },
  architecture: { label: "Architecture", short: "Architecture", icon: Network },
  scope: { label: "Scope", short: "Scope", icon: ListTree },
  brand: { label: "Look & Feel", short: "Look", icon: Palette },
  requirements: { label: "Requirements", short: "Requirements", icon: ClipboardList },
  tasks: { label: "Task Manager", short: "Tasks", icon: ListChecks },
  preview: { label: "Live Preview", short: "Preview", icon: MonitorPlay },
  logs: { label: "Terminal & Logs", short: "Terminal", icon: SquareTerminal },
  tests: { label: "Testing Center", short: "Tests", icon: FlaskConical },
  usage: { label: "Token & Cost Analytics", short: "Cost", icon: ChartColumn },
  versions: { label: "Version History", short: "Versions", icon: History },
  delivery: { label: "Delivery", short: "Delivery", icon: PackageCheck },
};

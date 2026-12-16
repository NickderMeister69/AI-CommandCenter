import { lazy } from "react";
import { BrowserRouter, Route, Routes } from "react-router-dom";
import { Layout } from "./components/Layout";
import { LiveProvider } from "./LiveProvider";
import { Dashboard } from "./pages/Dashboard";

// Seiten außer dem Dashboard werden erst beim ersten Aufruf geladen (kleinerer Start).
const Agents = lazy(() => import("./pages/Agents").then((m) => ({ default: m.Agents })));
const ClaudeCode = lazy(() => import("./pages/ClaudeCode").then((m) => ({ default: m.ClaudeCode })));
const Monitor = lazy(() => import("./pages/Monitor").then((m) => ({ default: m.Monitor })));
const Network = lazy(() => import("./pages/Network").then((m) => ({ default: m.Network })));
const Projects = lazy(() => import("./pages/Projects").then((m) => ({ default: m.Projects })));
const Benchmark = lazy(() => import("./pages/Benchmark").then((m) => ({ default: m.Benchmark })));
const Routing = lazy(() => import("./pages/Routing").then((m) => ({ default: m.Routing })));
const TaskDetail = lazy(() => import("./pages/TaskDetail").then((m) => ({ default: m.TaskDetail })));
const Tasks = lazy(() => import("./pages/Tasks").then((m) => ({ default: m.Tasks })));
const Usage = lazy(() => import("./pages/Usage").then((m) => ({ default: m.Usage })));
export function App() {
  return (
    <LiveProvider>
      <BrowserRouter>
        <Routes>
          <Route element={<Layout />}>
            <Route index element={<Dashboard />} />
            <Route path="agents" element={<Agents />} />
            <Route path="tasks" element={<Tasks />} />
            <Route path="tasks/:id" element={<TaskDetail />} />
            <Route path="projects" element={<Projects />} />
            <Route path="monitor" element={<Monitor />} />
            <Route path="netz" element={<Network />} />
            <Route path="claude-code" element={<ClaudeCode />} />
            <Route path="usage" element={<Usage />} />
            <Route path="benchmark" element={<Benchmark />} />
            <Route path="routing" element={<Routing />} />
            <Route path="*" element={<p className="text-slate-400">Seite nicht gefunden.</p>} />
          </Route>
        </Routes>
      </BrowserRouter>
    </LiveProvider>
  );
}

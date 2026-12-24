import { AppShell } from './components/layout/AppShell';
import { WorkspaceProvider } from './state/workspaceStore';

export default function App() {
  return (
    <WorkspaceProvider>
      <AppShell />
    </WorkspaceProvider>
  );
}

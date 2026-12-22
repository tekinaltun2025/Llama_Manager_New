import { useState, useEffect } from 'react';
import { Link, useLocation, useNavigate } from 'react-router-dom';
import {
  Database,
  Cpu,
  Sliders,
  FileText,
  MessageSquare,
  Layout,
  Settings,
  BarChart3,
  Boxes,
  Power,
  Menu,
  X,
  Search,
  Server,
} from 'lucide-react';
import { useModelStore } from '@/store';
import { useWebSocket } from '@/hooks/useWebSocket';
import TerminalDrawer from './TerminalDrawer';

const navigation = [
  { name: 'GGUF Hub', href: '/hub', icon: Search },
  { name: 'Model Hub (Yerel)', href: '/', icon: Database },
  { name: 'GGUF Inspector', href: '/inspector', icon: FileText },
  { name: 'Çiftlik', href: '/farm', icon: Server },
  { name: 'Runner Control', href: '/runner', icon: Cpu },
  { name: 'Parameter Studio', href: '/studio', icon: Sliders },
  { name: 'Playground', href: '/playground', icon: MessageSquare },
  { name: 'Arena', href: '/arena', icon: Layout },
  { name: 'Quantize & Bench', href: '/quantize', icon: Boxes },
  { name: 'Settings', href: '/settings', icon: Settings },
];

export default function Dashboard({ children }) {
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const { setActiveProcesses, hardware, setHardware } = useModelStore();
  const location = useLocation();

  // WS: Processes
  useWebSocket('/ws/processes', (data) => {
    if (data.type === 'process_list') {
      setActiveProcesses(data.data);
    }
  });

  // WS: Hardware
  useWebSocket('/ws/hardware', (data) => {
    if (data.type === 'hardware') {
      setHardware(data.data);
    }
  });

  return (
    <div className="h-screen flex flex-col overflow-hidden bg-background">
      <div className="flex flex-1 overflow-hidden">
        {/* Mobile sidebar overlay */}
        <div
          className={`fixed inset-0 flex z-40 lg:hidden ${
            sidebarOpen ? '' : 'pointer-events-none'
          }`}
        >
          <div
            className={`fixed inset-0 bg-black/60 transition-opacity ${
              sidebarOpen ? 'opacity-100' : 'opacity-0'
            }`}
            onClick={() => setSidebarOpen(false)}
          />
          <div
            className={`relative flex-1 flex flex-col max-w-xs w-full bg-card transition-transform ${
              sidebarOpen ? 'translate-x-0' : '-translate-x-full'
            }`}
          >
            <div className="absolute top-0 right-0 -mr-12 pt-2">
              <button
                className="ml-1 flex items-center justify-center h-10 w-10 rounded-full focus:outline-none"
                onClick={() => setSidebarOpen(false)}
              >
                <X className="h-6 w-6 text-white" />
              </button>
            </div>
            <SidebarContent currentPath={location.pathname} />
          </div>
        </div>

        {/* Desktop sidebar */}
        <div className="hidden lg:flex lg:flex-shrink-0">
          <div className="flex flex-col w-64 border-r border-border bg-card">
            <SidebarContent currentPath={location.pathname} />
          </div>
        </div>

        {/* Main content */}
        <div className="flex flex-col w-0 flex-1 overflow-hidden">
          {/* Top bar with hardware telemetry */}
          <div className="relative z-10 flex-shrink-0 flex h-16 bg-card border-b border-border shadow-sm">
            <button
              className="px-4 border-r border-border text-muted-foreground focus:outline-none lg:hidden"
              onClick={() => setSidebarOpen(true)}
            >
              <Menu className="h-6 w-6" />
            </button>
            <div className="flex-1 px-4 flex items-center justify-between gap-4">
              <div className="flex items-center gap-4 text-xs font-medium text-muted-foreground">
                <div className="flex items-center gap-1.5">
                  <BarChart3 className="h-4 w-4" />
                  <span>CPU {hardware.cpu_percent}%</span>
                </div>
                <div className="border-l border-border h-4" />
                <span>RAM {hardware.ram_percent}%</span>
                {hardware.vram_percent != null && hardware.gpu_backend !== 'ROCm/UMA' && (
                  <>
                    <div className="border-l border-border h-4" />
                    <span title={hardware.gpu_backend || undefined}>
                      {hardware.gpu_backend === 'ROCm/UMA' ? 'UMA' : 'VRAM'} {hardware.vram_percent}%
                    </span>
                  </>
                )}
                {hardware.gpu_util !== null && hardware.gpu_util !== undefined && (
                  <>
                    <div className="border-l border-border h-4" />
                    <span title={hardware.gpu_name || undefined}>GPU {hardware.gpu_util}%</span>
                  </>
                )}
                {hardware.gpu_temp !== null && hardware.gpu_temp !== undefined && (
                  <>
                    <div className="border-l border-border h-4" />
                    <span>{hardware.gpu_temp}°C</span>
                  </>
                )}
              </div>
              <div className="flex items-center gap-2">
                <button className="px-3 py-1.5 border rounded-md text-sm hover:bg-accent flex items-center gap-2 transition-colors">
                  <Power className="h-4 w-4 text-emerald-400" />
                  <span className="hidden sm:inline">Engine Online</span>
                </button>
              </div>
            </div>
          </div>

          <main className="flex-1 relative overflow-y-auto focus:outline-none scrollbar-thin scrollbar-thumb-border">
            <div className="py-6 px-4 sm:px-6 lg:px-8 max-w-7xl mx-auto">{children}</div>
          </main>
        </div>
      </div>

      {/* MODÜL F: Canlı Terminal Drawer */}
      <TerminalDrawer />
    </div>
  );
}

function SidebarContent({ currentPath }) {
  return (
    <div className="flex flex-col flex-grow pt-5 pb-4 overflow-y-auto scrollbar-none">
      <div className="flex items-center flex-shrink-0 px-4 mb-8">
        <div>
          <h1 className="text-xl font-black tracking-tighter text-foreground">
            llama<span className="text-primary">.</span>manager
          </h1>
          <p className="text-[10px] font-bold text-muted-foreground uppercase tracking-widest leading-none">
            llama.cpp process studio
          </p>
        </div>
      </div>
      <nav className="flex-1 px-3 space-y-1">
        {navigation.map((item) => {
          const isActive = currentPath === item.href;
          const Icon = item.icon;
          return (
            <Link
              key={item.name}
              to={item.href}
              className={`group flex items-center px-3 py-2 text-sm font-medium rounded-lg transition-all duration-200 ${
                isActive
                  ? 'bg-primary text-primary-foreground shadow-lg shadow-primary/20'
                  : 'text-muted-foreground hover:bg-accent hover:text-foreground'
              }`}
            >
              <Icon className={`mr-3 flex-shrink-0 h-4 w-4 ${isActive ? 'text-primary-foreground' : ''}`} />
              {item.name}
            </Link>
          );
        })}
      </nav>
    </div>
  );
}

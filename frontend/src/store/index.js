import { create } from 'zustand';

export const useModelStore = create((set) => ({
  availableModels: [], // ModelFile listesi
  activeProcesses: [], // ActiveModelProcess listesi
  error: null,
  hardware: {
    cpu_percent: 0,
    cpu_cores: 0,
    ram_used: 0,
    ram_total: 0,
    ram_percent: 0,
    gpu_name: null,
    vram_used: null,
    vram_total: null,
    vram_percent: null,
    gpu_temp: null,
  },

  setAvailableModels: (models) => set({ availableModels: models }),
  setActiveProcesses: (processes) => set({ activeProcesses: processes }),
  setError: (error) => set({ error }),
  setHardware: (hw) => set({ hardware: hw }),
}));

import { useState, useEffect } from 'react';
import { Play } from 'lucide-react';
import { useModelStore } from '@/store';
import { modelsApi, runnerApi } from '@/lib/api';
import { formatBytes } from '@/lib/utils';
import { Modal, Slider } from '@/components/shared/Modal';
import { useT } from '@/lib/i18n';

function LoadParamsModal({ model, isOpen, onClose, onConfirm }) {
    const { t } = useT();
    const [params, setParams] = useState({
        n_ctx: 4096,
        n_gpu_layers: 99,
        n_threads: 8,
        flash_attn: false
    });

    const handleParamChange = (key, value) => {
        setParams(prev => ({ ...prev, [key]: value }));
    };

    return (
        <Modal isOpen={isOpen} onClose={onClose} title={t('hub.loadTitle', { name: model?.name })}>
            <div className="space-y-4">
                <Slider label={t('rc.ctx')} value={params.n_ctx} onChange={v => handleParamChange('n_ctx', v)} min={512} max={32768} step={512} />
                <Slider label={t('rc.gpuLayers')} value={params.n_gpu_layers} onChange={v => handleParamChange('n_gpu_layers', v)} min={0} max={128} step={1} />
                <Slider label={t('rc.threads')} value={params.n_threads} onChange={v => handleParamChange('n_threads', v)} min={1} max={32} step={1} />
                <div className="flex items-center justify-between">
                    <label className="text-sm font-medium">Flash Attention</label>
                    <input type="checkbox" checked={params.flash_attn} onChange={e => handleParamChange('flash_attn', e.target.checked)} />
                </div>
                <div className="pt-4 flex justify-end gap-2">
                    <button onClick={onClose} className="px-4 py-2 border rounded-md text-sm">{t('common.cancel')}</button>
                    <button onClick={() => onConfirm(params)} className="px-4 py-2 border rounded-md text-sm bg-primary text-primary-foreground">{t('hub.loadModel')}</button>
                </div>
            </div>
        </Modal>
    );
}

export default function ModelHub() {
  const { t } = useT();
  const { availableModels, setAvailableModels, loading, setLoading, activeProcesses } = useModelStore();
  const [selectedModel, setSelectedModel] = useState(null);

  useEffect(() => { loadAvailableModels(); }, []);

  const loadAvailableModels = async () => {
    setLoading(true);
    try {
      const response = await modelsApi.list();
      setAvailableModels(response.data);
    } catch (error) {
      console.error('Failed to load models:', error);
    } finally {
      setLoading(false);
    }
  };

  const handleConfirmLoad = async (params) => {
    if (!selectedModel) return;
    try {
      // runnerApi.load şimdi ikinci argüman olarak bir {params: ...} objesi bekliyor.
      await runnerApi.load(selectedModel.name, { params });
    } catch (error) {
      alert(t('hub.failedLoad', { msg: error.response?.data?.detail || error.message }));
    }
    setSelectedModel(null); // Close modal
  };

  const isModelLoaded = (modelName) => activeProcesses.some(p => p.model_path.endsWith(modelName));

  return (
    <>
        <LoadParamsModal isOpen={!!selectedModel} model={selectedModel} onClose={() => setSelectedModel(null)} onConfirm={handleConfirmLoad} />
        <div className="space-y-6">
            <h2 className="text-3xl font-bold">{t('hub.title')}</h2>
            <div className="grid gap-4 md:grid-cols-2 lg:grid-cols-3">
                {loading ? <p>{t('hub.loadingModels')}</p> : availableModels.map(model => (
                    <div key={model.name} className="border p-4 rounded-lg bg-card">
                        <h3 className="font-bold truncate">{model.name}</h3>
                        <p className="text-sm text-muted-foreground">{formatBytes(model.size_bytes)}</p>
                        <div className="mt-4">
                            <button 
                                onClick={() => setSelectedModel(model)}
                                disabled={isModelLoaded(model.name)}
                                className="w-full flex items-center justify-center px-4 py-2 border rounded-md text-sm bg-primary text-primary-foreground disabled:bg-secondary"
                            >
                                <Play className="h-4 w-4 mr-2"/> {isModelLoaded(model.name) ? t('common.loaded') : t('common.load')}
                            </button>
                        </div>
                    </div>
                ))}
            </div>
        </div>
    </>
  );
}

import { useState, useEffect } from 'react';
import { FileText, Image, Cpu as CPU, Layers, MemoryStick as Memory, CircuitBoard as Chip, Activity, AlertTriangle } from 'lucide-react';
import { ggufApi } from '@/lib/api';
import { formatBytes } from '@/lib/utils';

export default function GGUFMetadataInspector() {
  const [localModels, setLocalModels] = useState([]);
  const [selectedFile, setSelectedFile] = useState(null);
  const [metadata, setMetadata] = useState(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(null);

  useEffect(() => {
    loadLocalModels();
  }, []);

  const loadLocalModels = async () => {
    try {
      const res = await ggufApi.listWithMeta();
      setLocalModels(res.data);
    } catch (e) {
      console.error('Failed to load models:', e);
    }
  };

  const handleInspect = async (filename) => {
    setSelectedFile(filename);
    setLoading(true);
    setError(null);
    setMetadata(null);
    try {
      const res = await ggufApi.getMetadata(filename);
      setMetadata(res.data);
    } catch (e) {
      setError(e.response?.data?.detail || e.message || 'Bilinmeyen hata');
      console.error('Failed to read metadata:', e);
    } finally {
      setLoading(false);
    }
  };

  const metaRow = (label, value, Icon) => (
    <div className="flex items-center gap-3 py-2 border-b border-border">
      <div className="w-20 text-muted-foreground text-sm">{label}</div>
      {Icon && <Icon className="h-4 w-4 text-muted-foreground" />}
      <div className="flex-1 text-sm font-mono text-foreground">{value}</div>
    </div>
  );

  return (
    <div className="space-y-6">
      <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-4">
        <div>
          <h2 className="text-3xl font-bold">GGUF Metadata Inspector</h2>
          <p className="text-muted-foreground">
            .gguf dosyasının binary header'ını okumak için modele tıklayın. Belleğe
            yüklenmeden mimari, katman sayısı, bağlam uzunluğu ve chat template
            bilgileri gösterilir.
          </p>
        </div>
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-12 gap-6">
        {/* Left: Model list */}
        <div className="lg:col-span-4 border rounded-lg p-6 bg-card">
          <h3 className="font-semibold mb-4">Yerel GGUF Dosyaları</h3>
          <div className="space-y-2">
            {localModels.length === 0 ? (
              <p className="text-xs text-muted-foreground">Yerel GGUF dosyası bulunamadı.</p>
            ) : (
              localModels.map((m) => (
                <div
                  key={m.name}
                  onClick={() => handleInspect(m.name)}
                  className={`cursor-pointer p-3 rounded-md border transition-colors ${
                    selectedFile === m.name
                      ? 'bg-primary/10 border-primary'
                      : 'bg-secondary hover:bg-secondary/50'
                  }`}
                >
                  <div className="flex justify-between items-start mb-1">
                    <span className="font-medium truncate">{m.name}</span>
                    <span className="text-xs text-muted-foreground">
                      {formatBytes(m.size_bytes)}
                    </span>
                  </div>
                  {m.metadata && (
                    <div className="text-xs text-muted-foreground mt-1">
                      {m.metadata.architecture} • {m.metadata.block_count} katman
                    </div>
                  )}
                </div>
              ))
            )}
          </div>
        </div>

        {/* Right: Metadata detail */}
        <div className="lg:col-span-8 border rounded-lg p-6 bg-card">
          {!selectedFile ? (
            <div className="h-64 flex flex-col items-center justify-center text-muted-foreground">
              <FileText className="h-12 w-12 mb-2 opacity-50" />
              <p>Bir model dosyası seçin</p>
            </div>
          ) : loading ? (
            <div className="h-64 flex items-center justify-center">
              <Activity className="h-6 w-6 animate-spin" />
            </div>
          ) : error ? (
            <div className="h-64 flex flex-col items-center justify-center text-destructive text-center px-4">
              <AlertTriangle className="h-8 w-8 mb-2" />
              <p>Okunamadı: {error}</p>
            </div>
          ) : metadata ? (
            <>
              <div className="flex items-center gap-2 mb-6">
                <h3 className="font-semibold">{metadata.filename}</h3>
                <span className="px-2 py-0.5 rounded text-xs border text-muted-foreground">
                  {metadata.file_type}
                </span>
              </div>

              <div className="grid grid-cols-2 gap-4 mb-6">
                {metaRow('Mimari', metadata.architecture, CPU)}
                {metaRow('Katman Sayısı', metadata.block_count, Layers)}
                {metaRow('Bağlam Uzunluğu', metadata.context_length, Memory)}
                {metaRow('Embedding Boyutu', metadata.embedding_length, Chip)}
                {metaRow('Kelime Hazinesi', metadata.vocab_size, Activity)}
                {metaRow('Tensor Sayısı', metadata.tensor_count, Activity)}
                {metaRow('Rope Türü', metadata.rope_type || '—', Chip)}
              </div>

              {metadata.chat_template && (
                <div className="mb-6">
                  <h4 className="font-semibold mb-2">Chat Template (Jinja)</h4>
                  <div className="bg-muted p-3 rounded text-xs font-mono overflow-x-auto max-h-64 overflow-y-auto">
                    {metadata.chat_template}
                  </div>
                </div>
              )}

              {(metadata.mmproj_path || metadata.lora_adapters.length > 0) && (
                <div className="mt-6">
                  <h4 className="font-semibold mb-2">Eşleştirilmiş Dosyalar</h4>
                  {metadata.mmproj_path && (
                    <div className="flex items-center gap-2 mb-2 text-sm">
                      <Image className="h-4 w-4" /> <span>{metadata.mmproj_path}</span>
                    </div>
                  )}
                  {metadata.lora_adapters.map((a, i) => (
                    <div key={i} className="flex items-center gap-2 text-sm mb-1">
                      <Chip className="h-4 w-4" /> <span>{a}</span>
                    </div>
                  ))}
                </div>
              )}

              {!metadata.chat_template && !metadata.mmproj_path && metadata.lora_adapters.length === 0 && (
                <div className="mt-6 p-3 bg-muted rounded text-xs">
                  <AlertTriangle className="h-4 w-4 mr-1" /> Chat template, mmproj veya LoRA adapter bilgisi bulunamadı.
                </div>
              )}
            </>
          ) : null}
        </div>
      </div>
    </div>
  );
}

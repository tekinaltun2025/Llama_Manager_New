import { Link } from 'react-router-dom';
import { useT } from '@/lib/i18n';

export default function NotFound() {
  const { t } = useT();
  return (
    <div className="space-y-3">
      <h1 className="text-2xl font-bold">{t('notFound.title')}</h1>
      <p className="text-muted-foreground">{t('notFound.text')}</p>
      <Link to="/" className="text-primary hover:underline">{t('notFound.home')}</Link>
    </div>
  );
}

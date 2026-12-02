import { useEffect, useMemo, useState } from 'react';
import type { ChangeEvent } from 'react';
import type { ImportPreview, ImportBatch } from '../types/import.types';
import { previewTransactionImport } from '../services/importService';
import { useImportBatch } from '../hooks/useImportBatch';

type WizardStep = 'file' | 'preview' | 'progress' | 'result';

const MAX_FILE_SIZE = 5 * 1024 * 1024;
const TEMPLATE_HEADERS = ['fecha', 'monto', 'tipo', 'concepto', 'categoria', 'monedero', 'moneda'];
const TEMPLATE_ERROR = 'El archivo no respeta la plantilla de KhipuBot. Descarga la plantilla e inténtalo de nuevo.';

function normalizeHeader(value: string): string {
  return value.normalize('NFD').replace(/[\u0300-\u036f]/gu, '').trim().toLocaleLowerCase();
}

function isTemplateHeader(headers: string[]): boolean {
  return headers.length === TEMPLATE_HEADERS.length
    && headers.every((header, index) => normalizeHeader(header) === TEMPLATE_HEADERS[index]);
}

function formatApiError(error: unknown, fallback: string): string {
  return error instanceof Error ? error.message : fallback;
}

function getProgressPercent(batch: ImportBatch): number {
  if (batch.total_rows <= 0) return 0;
  return Math.min(100, Math.round((Math.min(batch.processed_rows, batch.total_rows) / batch.total_rows) * 100));
}

export function ImportWizard() {
  const { batch, batchQuery, importsQuery, createMutation, clearBatch, retryBatchQuery } = useImportBatch();
  const [step, setStep] = useState<WizardStep>('file');
  const [file, setFile] = useState<File | null>(null);
  const [preview, setPreview] = useState<ImportPreview | null>(null);
  const [fileError, setFileError] = useState('');
  const [previewError, setPreviewError] = useState('');
  const [previewPending, setPreviewPending] = useState(false);

  useEffect(() => {
    if (!batch) return;
    setStep(batch.status === 'COMPLETED' || batch.status === 'PARTIAL' || batch.status === 'FAILED'
      ? 'result'
      : 'progress');
  }, [batch]);

  const currentStepIndex = useMemo(() => ['file', 'preview', 'progress', 'result'].indexOf(step), [step]);
  const progressPercent = batch ? getProgressPercent(batch) : 0;
  const queryError = batchQuery.error ?? importsQuery.error;

  function handleFileChange(event: ChangeEvent<HTMLInputElement>) {
    createMutation.reset();
    const selectedFile = event.target.files?.[0] ?? null;
    setFileError('');
    setPreviewError('');
    setPreview(null);
    if (!selectedFile) {
      setFile(null);
      return;
    }
    if (!/\.(xlsx|csv)$/iu.test(selectedFile.name)) {
      setFile(null);
      setFileError('Selecciona un archivo .xlsx o .csv.');
      return;
    }
    if (selectedFile.size > MAX_FILE_SIZE) {
      setFile(null);
      setFileError('El archivo no puede superar los 5 MB.');
      return;
    }
    setFile(selectedFile);
  }

  async function handlePreview() {
    if (!file) {
      setFileError('Selecciona un archivo .xlsx o .csv.');
      return;
    }
    setPreviewPending(true);
    setPreviewError('');
    try {
      const result = await previewTransactionImport(file);
      if (!isTemplateHeader(result.headers)) {
        setPreviewError(TEMPLATE_ERROR);
        return;
      }
      setPreview(result);
      setStep('preview');
    } catch (error) {
      setPreviewError(formatApiError(error, 'No pudimos leer el archivo. Inténtalo nuevamente.'));
    } finally {
      setPreviewPending(false);
    }
  }

  function handleStartImport() {
    if (!file) return;
    createMutation.mutate({ file });
  }

  function startAnotherImport() {
    clearBatch();
    createMutation.reset();
    setFile(null);
    setPreview(null);
    setFileError('');
    setPreviewError('');
    setStep('file');
  }

  return (
    <main className="h-full w-full overflow-y-auto bg-gray-50 px-4 pb-24 sm:px-6">
      <div className="mx-auto w-full max-w-3xl">
        <header className="mb-6 flex min-h-[4.5rem] items-center border-b border-gray-200 bg-white">
          <h1 className="font-semibold text-ink-900">Importar movimientos</h1>
        </header>

        <ol aria-label="Pasos de importación" className="mb-6 grid grid-cols-2 gap-2 text-center text-xs text-ink-600 sm:grid-cols-4">
          {['Archivo', 'Previsualización', 'Progreso', 'Resultado'].map((label, index) => (
            <li key={label} aria-current={currentStepIndex === index ? 'step' : undefined}
              className={`min-w-0 break-words rounded-md px-1 py-2 leading-tight ${currentStepIndex === index ? 'bg-brand-100 font-semibold text-brand-700' : 'bg-white'}`}>
              {index + 1}. {label}
            </li>
          ))}
        </ol>

        {importsQuery.isPending && !batch && (
          <p role="status" className="rounded-lg bg-white p-5 text-sm text-ink-600">Buscando una importación en curso…</p>
        )}

        {queryError && (
          <section role="alert" className="mb-5 rounded-lg border border-danger-300 bg-white p-4 text-sm text-danger-700">
            <p>No pudimos consultar el estado de la importación.</p>
            <button type="button" onClick={() => void retryBatchQuery()} className="mt-2 min-h-11 rounded-md px-3 font-medium text-brand-700 hover:bg-brand-50">
              Reintentar consulta
            </button>
          </section>
        )}

        {step === 'file' && !importsQuery.isPending && !queryError && (
          <section aria-labelledby="import-file-heading" className="space-y-5 rounded-xl border border-ink-300 bg-white p-5 shadow-sm">
            <div>
              <h2 id="import-file-heading" className="text-lg font-semibold text-ink-900">Selecciona tu archivo</h2>
              <p className="mt-1 text-sm text-ink-600">Admitimos archivos Excel (.xlsx) o CSV de hasta 5 MB.</p>
            </div>
            <label htmlFor="import-file" className="block text-sm font-medium text-ink-700">Archivo Excel o CSV</label>
            <input id="import-file" type="file" accept=".xlsx,.csv"
              onChange={handleFileChange}
              className="block min-h-11 w-full rounded-md border border-ink-300 bg-white p-2 text-sm" />
            {file && <p className="text-sm text-ink-600">Seleccionado: {file.name}</p>}
            {fileError && <p role="alert" className="text-sm text-danger-700">{fileError}</p>}
            {previewError && <p role="alert" className="text-sm text-danger-700">{previewError}</p>}
            <div className="flex flex-wrap items-center gap-3">
              <button type="button" disabled={!file || previewPending} onClick={() => void handlePreview()}
                className="min-h-11 rounded-md bg-brand-600 px-4 font-medium text-white hover:bg-brand-700 disabled:cursor-not-allowed disabled:opacity-50">
                {previewPending ? 'Leyendo archivo…' : previewError ? 'Reintentar lectura' : 'Analizar archivo'}
              </button>
              <a href="/KhipuBot_Plantilla_Importacion.xlsx" download
                className="min-h-11 content-center rounded-md px-3 text-sm font-medium text-brand-700 underline">
                Descargar plantilla de importación
              </a>
            </div>
          </section>
        )}

        {step === 'preview' && preview && (
          <section aria-labelledby="import-preview-heading" className="space-y-5 rounded-xl border border-ink-300 bg-white p-5 shadow-sm">
            <div>
              <h2 id="import-preview-heading" className="text-lg font-semibold text-ink-900">Previsualiza tus movimientos</h2>
              <p className="mt-1 text-sm text-ink-600">Confirma que las columnas coincidan con la plantilla oficial.</p>
            </div>
            <div>
              <h3 className="mb-2 text-sm font-semibold text-ink-800">Muestra de datos</h3>
              <div className="overflow-x-auto">
                <table className="min-w-full border-collapse text-left text-xs">
                  <thead><tr>{preview.headers.map((header, index) => <th key={`${header}-${index}`} className="border border-ink-200 bg-gray-50 px-2 py-2">{header}</th>)}</tr></thead>
                  <tbody>{preview.sample_rows.map((row, rowIndex) => (
                    <tr key={rowIndex}>{preview.headers.map((_, columnIndex) => (
                      <td key={columnIndex} className="border border-ink-200 px-2 py-2">{row[columnIndex] ?? ''}</td>
                    ))}</tr>
                  ))}</tbody>
                </table>
              </div>
            </div>
            <p className="text-sm text-ink-600">Movimientos idénticos pueden descartarse como duplicados.</p>
            {createMutation.error && <p role="alert" className="text-sm text-danger-700">{createMutation.error.message}</p>}
            <div className="flex flex-wrap gap-3">
              <button type="button" onClick={() => setStep('file')} className="min-h-11 rounded-md border border-ink-300 px-4 font-medium text-ink-700">Volver</button>
              <button type="button" disabled={createMutation.isPending} onClick={handleStartImport}
                className="min-h-11 rounded-md bg-brand-600 px-4 font-medium text-white hover:bg-brand-700 disabled:cursor-not-allowed disabled:opacity-50">
                {createMutation.isPending ? 'Enviando…' : 'Importar movimientos'}
              </button>
            </div>
          </section>
        )}

        {step === 'progress' && batch && (
          <section aria-labelledby="import-progress-heading" className="space-y-5 rounded-xl border border-ink-300 bg-white p-5 shadow-sm">
            <h2 id="import-progress-heading" className="text-lg font-semibold text-ink-900">Importación en progreso</h2>
            <p className="text-sm text-ink-600">Archivo: {batch.filename}</p>
            <div role="progressbar" aria-label="Movimientos procesados" aria-valuemin={0}
              aria-valuemax={Math.max(1, batch.total_rows)}
              aria-valuenow={Math.min(batch.processed_rows, Math.max(1, batch.total_rows))}
              aria-valuetext={`${batch.processed_rows} de ${batch.total_rows} movimientos procesados`}
              className="h-4 overflow-hidden rounded-full bg-gray-200">
              <div className="h-full bg-brand-600 transition-all" style={{ width: `${progressPercent}%` }} />
            </div>
            <p role="status" className="text-sm text-ink-700">{batch.processed_rows} de {batch.total_rows} movimientos procesados</p>
            {createMutation.error && <p role="status" className="text-sm text-ink-700">{createMutation.error.message}</p>}
          </section>
        )}

        {step === 'result' && batch && (
          <ImportResult batch={batch} onImportAnother={startAnotherImport} />
        )}

        {step === 'file' && createMutation.error && !importsQuery.isPending && (
          <p role="alert" className="mt-4 text-sm text-danger-700">{createMutation.error.message}</p>
        )}
      </div>
    </main>
  );
}

function ImportResult({ batch, onImportAnother }: { batch: ImportBatch; onImportAnother: () => void }) {
  const rowErrors = batch.errors.filter((error) => error.code !== 'DUPLICATE_ROW');
  const duplicateRows = batch.errors.filter((error) => error.code === 'DUPLICATE_ROW');
  const title = batch.status === 'COMPLETED'
    ? 'Importación completada'
    : batch.status === 'PARTIAL'
      ? 'Importación parcial'
      : 'Importación fallida';

  return (
    <section aria-labelledby="import-result-heading" className="space-y-5 rounded-xl border border-ink-300 bg-white p-5 shadow-sm">
      <div>
        <h2 id="import-result-heading" className="text-lg font-semibold text-ink-900">{title}</h2>
        <p className="mt-1 text-sm text-ink-600">{batch.filename}</p>
      </div>
      {batch.status === 'PARTIAL' && <p role="status" className="rounded-md bg-amber-50 p-3 text-sm text-amber-900">Algunos movimientos no se importaron. Puedes volver a subir el archivo después de corregirlo; los movimientos ya importados que no cambien se descartarán como duplicados y no se crearán de nuevo.</p>}
      <p className="text-sm text-ink-600">Los movimientos idénticos pueden descartarse como duplicados.</p>
      <dl className="grid grid-cols-2 gap-3 sm:grid-cols-4">
        <div className="rounded-md bg-gray-50 p-3"><dt className="text-xs text-ink-600">Creados</dt><dd className="mt-1 text-lg font-semibold">{batch.created}</dd></div>
        <div className="rounded-md bg-gray-50 p-3"><dt className="text-xs text-ink-600">Duplicados</dt><dd className="mt-1 text-lg font-semibold">{batch.duplicated}</dd></div>
        <div className="rounded-md bg-gray-50 p-3"><dt className="text-xs text-ink-600">Fallidos</dt><dd className="mt-1 text-lg font-semibold">{batch.failed}</dd></div>
        <div className="rounded-md bg-gray-50 p-3"><dt className="text-xs text-ink-600">Asignados a Otros</dt><dd className="mt-1 text-lg font-semibold">{batch.assigned_to_others}</dd></div>
      </dl>
      <div>
        <h3 className="font-semibold text-ink-800">Errores por fila</h3>
        {rowErrors.length < batch.failed && (
          <p role="status" className="mt-2 text-sm text-ink-600">
            Solo se muestra una parte de los errores ({rowErrors.length} de {batch.failed} movimientos fallidos).
          </p>
        )}
        {rowErrors.length ? (
          <ul className="mt-2 space-y-2">
            {rowErrors.map((error, index) => (
              <li key={`${error.row}-${error.code}-${index}`} className="rounded-md border border-danger-200 p-3 text-sm">
                {error.row > 0
                  ? <><span className="font-medium">Fila {error.row} · {error.code}:</span> {error.message}</>
                  : error.message}
              </li>
            ))}
          </ul>
        ) : <p className="mt-2 text-sm text-ink-600">No hay errores por fila.</p>}
      </div>
      {duplicateRows.length > 0 && (
        <div>
          <h3 className="font-semibold text-ink-800">Filas duplicadas</h3>
          <ul className="mt-2 space-y-2">
            {duplicateRows.map((duplicate, index) => (
              <li key={`${duplicate.row}-${duplicate.code}-${index}`} className="rounded-md border border-ink-200 p-3 text-sm">
                <span className="font-medium">Fila {duplicate.row} · {duplicate.code}:</span> {duplicate.message}
              </li>
            ))}
          </ul>
        </div>
      )}
      <button type="button" onClick={onImportAnother} className="min-h-11 rounded-md bg-brand-600 px-4 font-medium text-white hover:bg-brand-700">
        Importar otro archivo
      </button>
    </section>
  );
}

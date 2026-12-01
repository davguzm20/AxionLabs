import { useEffect, useMemo, useState } from 'react';
import type { ChangeEvent } from 'react';
import { IMPORT_FIELDS, type ImportField, type ImportMapping, type ImportPreview, type ImportBatch } from '../types/import.types';
import { previewTransactionImport } from '../services/importService';
import { useImportBatch } from '../hooks/useImportBatch';

type WizardStep = 'file' | 'mapping' | 'progress' | 'result';

const MAX_FILE_SIZE = 5 * 1024 * 1024;
const FIELD_ALIASES: Record<ImportField, string[]> = {
  fecha: ['fecha', 'date'],
  monto: ['monto', 'importe', 'amount'],
  tipo: ['tipo', 'type'],
  concepto: ['concepto', 'description', 'descripcion'],
  categoria: ['categoria', 'category'],
  monedero: ['monedero', 'wallet'],
  moneda: ['moneda', 'currency'],
};

function normalizeHeader(value: string): string {
  return value.normalize('NFD').replace(/[\u0300-\u036f]/gu, '').trim().toLocaleLowerCase();
}

function suggestMapping(headers: string[]): ImportMapping {
  const mapping: ImportMapping = {};
  for (const field of IMPORT_FIELDS) {
    const aliases = FIELD_ALIASES[field.key].map(normalizeHeader);
    const match = headers.find((header) => aliases.includes(normalizeHeader(header)));
    if (match && !Object.values(mapping).includes(match)) mapping[field.key] = match;
  }
  return mapping;
}

function getMappingError(mapping: ImportMapping): string | null {
  const hasMissingRequiredField = IMPORT_FIELDS.some((field) => field.required && !mapping[field.key]);
  const selectedColumns = Object.values(mapping).filter((column): column is string => Boolean(column));
  if (hasMissingRequiredField) return 'Asigna una columna a cada campo obligatorio: fecha, monto, tipo y concepto.';
  if (new Set(selectedColumns).size !== selectedColumns.length) return 'No puedes asignar una misma columna a más de un campo.';
  return null;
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
  const [mapping, setMapping] = useState<ImportMapping>({});
  const [fileError, setFileError] = useState('');
  const [previewError, setPreviewError] = useState('');
  const [mappingError, setMappingError] = useState('');
  const [previewPending, setPreviewPending] = useState(false);

  useEffect(() => {
    if (!batch) return;
    setStep(batch.status === 'COMPLETED' || batch.status === 'PARTIAL' || batch.status === 'FAILED'
      ? 'result'
      : 'progress');
  }, [batch]);

  const currentStepIndex = useMemo(() => ['file', 'mapping', 'progress', 'result'].indexOf(step), [step]);
  const progressPercent = batch ? getProgressPercent(batch) : 0;
  const queryError = batchQuery.error ?? importsQuery.error;

  function handleFileChange(event: ChangeEvent<HTMLInputElement>) {
    createMutation.reset();
    const selectedFile = event.target.files?.[0] ?? null;
    setFileError('');
    setPreviewError('');
    setPreview(null);
    setMapping({});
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
      setPreview(result);
      setMapping(suggestMapping(result.headers));
      setStep('mapping');
    } catch (error) {
      setPreviewError(formatApiError(error, 'No pudimos leer el archivo. Inténtalo nuevamente.'));
    } finally {
      setPreviewPending(false);
    }
  }

  function updateMapping(field: ImportField, column: string) {
    setMapping((current) => ({ ...current, [field]: column || undefined }));
    setMappingError('');
  }

  function handleStartImport() {
    if (!file) return;
    const error = getMappingError(mapping);
    if (error) {
      setMappingError(error);
      return;
    }
    setMappingError('');
    createMutation.mutate({ file, mapping });
  }

  function startAnotherImport() {
    clearBatch();
    createMutation.reset();
    setFile(null);
    setPreview(null);
    setMapping({});
    setFileError('');
    setPreviewError('');
    setMappingError('');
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

        {step === 'mapping' && preview && (
          <section aria-labelledby="import-mapping-heading" className="space-y-5 rounded-xl border border-ink-300 bg-white p-5 shadow-sm">
            <div>
              <h2 id="import-mapping-heading" className="text-lg font-semibold text-ink-900">Previsualiza y asigna las columnas</h2>
              <p className="mt-1 text-sm text-ink-600">Los campos con * son obligatorios. Puedes dejar sin asignar los demás.</p>
            </div>
            <div className="grid gap-3 sm:grid-cols-2">
              {IMPORT_FIELDS.map((field) => (
                <label key={field.key} className="block text-sm font-medium text-ink-700">
                  {field.label}{field.required ? ' *' : ''}
                  <select value={mapping[field.key] ?? ''} onChange={(event) => updateMapping(field.key, event.target.value)}
                    className="mt-1 min-h-11 w-full rounded-md border border-ink-300 bg-white px-3">
                    <option value="">Sin asignar</option>
                    {preview.headers.map((header, index) => {
                      const selectedElsewhere = Object.entries(mapping).some(([key, value]) => key !== field.key && value === header);
                      return <option key={`${header}-${index}`} value={header} disabled={selectedElsewhere}>{header}</option>;
                    })}
                  </select>
                </label>
              ))}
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
            {mappingError && <p role="alert" className="text-sm text-danger-700">{mappingError}</p>}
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
        {batch.errors.length < batch.failed && (
          <p role="status" className="mt-2 text-sm text-ink-600">
            Solo se muestra una parte de los errores ({batch.errors.length} de {batch.failed} movimientos fallidos).
          </p>
        )}
        {batch.errors.length ? (
          <ul className="mt-2 space-y-2">
            {batch.errors.map((error, index) => (
              <li key={`${error.row}-${error.code}-${index}`} className="rounded-md border border-danger-200 p-3 text-sm">
                {error.row > 0
                  ? <><span className="font-medium">Fila {error.row} · {error.code}:</span> {error.message}</>
                  : error.message}
              </li>
            ))}
          </ul>
        ) : <p className="mt-2 text-sm text-ink-600">No hay errores por fila.</p>}
      </div>
      <button type="button" onClick={onImportAnother} className="min-h-11 rounded-md bg-brand-600 px-4 font-medium text-white hover:bg-brand-700">
        Importar otro archivo
      </button>
    </section>
  );
}

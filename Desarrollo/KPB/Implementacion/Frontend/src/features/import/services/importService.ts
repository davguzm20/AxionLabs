import { api } from '../../../lib/api';
import type { ImportBatch, ImportMapping, ImportPreview } from '../types/import.types';

const IMPORTS_PATH = '/transactions/import';

export function previewTransactionImport(file: File): Promise<ImportPreview> {
  const body = new FormData();
  body.append('file', file);
  return api<ImportPreview>(`${IMPORTS_PATH}/preview`, { method: 'POST', body });
}

export function createTransactionImport(file: File, mapping: ImportMapping): Promise<ImportBatch> {
  const body = new FormData();
  body.append('file', file);
  body.append('mapping', JSON.stringify(mapping));
  return api<ImportBatch>(IMPORTS_PATH, { method: 'POST', body });
}

export function getTransactionImport(id: string): Promise<ImportBatch> {
  return api<ImportBatch>(`${IMPORTS_PATH}/${encodeURIComponent(id)}`);
}

export function listTransactionImports(): Promise<{ data: ImportBatch[] }> {
  return api<{ data: ImportBatch[] }>(IMPORTS_PATH);
}

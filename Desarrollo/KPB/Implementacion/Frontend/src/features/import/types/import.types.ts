export type ImportBatchStatus = 'PENDING' | 'PROCESSING' | 'COMPLETED' | 'PARTIAL' | 'FAILED';

export interface ImportRowError {
  row: number;
  code: string;
  message: string;
}

export interface ImportBatch {
  id: string;
  filename: string;
  status: ImportBatchStatus;
  total_rows: number;
  processed_rows: number;
  created: number;
  duplicated: number;
  failed: number;
  assigned_to_others: number;
  errors: ImportRowError[];
  created_at: string;
  finished_at: string | null;
}

export interface ImportPreview {
  headers: string[];
  sample_rows: string[][];
}

export const IMPORT_POLLING_INTERVAL_MS = 1_500;

export function isImportBatchTerminal(status: ImportBatchStatus): boolean {
  return status === 'COMPLETED' || status === 'PARTIAL' || status === 'FAILED';
}

export function findActiveImportBatch(batches: ImportBatch[]): ImportBatch | undefined {
  return batches
    .filter((batch) => batch.status === 'PENDING' || batch.status === 'PROCESSING')
    .sort((first, second) => second.created_at.localeCompare(first.created_at))[0];
}

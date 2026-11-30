import { useEffect, useRef, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { ApiError } from '../../../lib/api';
import { createTransactionImport, getTransactionImport, listTransactionImports } from '../services/importService';
import type { ImportBatch, ImportMapping } from '../types/import.types';
import { findActiveImportBatch, IMPORT_POLLING_INTERVAL_MS, isImportBatchTerminal } from '../types/import.types';

const importsListQueryKey = ['imports', 'list'] as const;
const importBatchQueryKey = (id: string) => ['imports', 'batch', id] as const;
const queriesToInvalidate = [
  ['history'],
  ['transactions'],
  ['wallets'],
  ['budgets'],
  ['notifications'],
  ['dashboard'],
] as const;

export function useImportBatch() {
  const queryClient = useQueryClient();
  const [batchId, setBatchId] = useState<string | null>(null);
  const invalidatedBatches = useRef(new Set<string>());
  const initialRecoveryDone = useRef(false);

  const importsQuery = useQuery({
    queryKey: importsListQueryKey,
    queryFn: listTransactionImports,
  });
  const activeBatch = importsQuery.data
    ? findActiveImportBatch(importsQuery.data.data)
    : undefined;

  useEffect(() => {
    if (initialRecoveryDone.current || importsQuery.isPending || importsQuery.isError) return;
    initialRecoveryDone.current = true;
    if (activeBatch) setBatchId(activeBatch.id);
  }, [activeBatch, importsQuery.isError, importsQuery.isPending]);

  const batchQuery = useQuery({
    queryKey: batchId ? importBatchQueryKey(batchId) : ['imports', 'batch', 'none'],
    queryFn: () => getTransactionImport(batchId!),
    enabled: batchId !== null,
    refetchInterval: (query) => {
      const currentStatus = query.state.data?.status;
      return currentStatus && isImportBatchTerminal(currentStatus)
        ? false
        : IMPORT_POLLING_INTERVAL_MS;
    },
  });
  const batch = batchQuery.data ?? activeBatch;

  useEffect(() => {
    if (!batch || !isImportBatchTerminal(batch.status) || invalidatedBatches.current.has(batch.id)) return;
    invalidatedBatches.current.add(batch.id);
    for (const queryKey of queriesToInvalidate) {
      void queryClient.invalidateQueries({ queryKey });
    }
  }, [batch, queryClient]);

  const createMutation = useMutation({
    mutationFn: ({ file, mapping }: { file: File; mapping: ImportMapping }) => createTransactionImport(file, mapping),
    onSuccess: (createdBatch) => {
      queryClient.setQueryData(importBatchQueryKey(createdBatch.id), createdBatch);
      setBatchId(createdBatch.id);
      void queryClient.invalidateQueries({ queryKey: importsListQueryKey });
    },
    onError: async (error) => {
      if (!(error instanceof ApiError) || (error.status !== 409 && error.code !== 'IMPORT_IN_PROGRESS')) return;
      const result = await importsQuery.refetch();
      const active = result.data ? findActiveImportBatch(result.data.data) : undefined;
      if (active) setBatchId(active.id);
    },
  });

  function clearBatch() {
    const finishedBatch = batchQuery.data;
    if (finishedBatch) {
      queryClient.setQueryData<{ data: ImportBatch[] }>(importsListQueryKey, (previous) => previous
        ? { data: previous.data.map((item) => item.id === finishedBatch.id ? finishedBatch : item) }
        : previous);
    }
    if (batchId) queryClient.removeQueries({ queryKey: importBatchQueryKey(batchId), exact: true });
    setBatchId(null);
  }

  return {
    batch,
    batchQuery,
    importsQuery,
    createMutation,
    clearBatch,
    retryBatchQuery: batchId ? batchQuery.refetch : importsQuery.refetch,
  };
}

import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';
import { ImportWizard } from './ImportWizard';
import type { ImportBatch } from '../types/import.types';
import { installNativeMultipartMocks } from '../../../test/cu03TestUtils';
import { renderWithTestRouter } from '../../../test/cu01Cu02TestUtils';
import { resetFrontendState } from '../../../test/resetFrontendState';
import { server } from '../../../mocks/server';

const completedBatch: ImportBatch = {
  id: 'import-complete',
  filename: 'movimientos.csv',
  status: 'COMPLETED',
  total_rows: 2,
  processed_rows: 2,
  created: 2,
  duplicated: 0,
  failed: 0,
  assigned_to_others: 0,
  errors: [],
  created_at: '2026-11-29T10:00:00Z',
  finished_at: '2026-11-29T10:00:02Z',
};

const partialBatch: ImportBatch = {
  ...completedBatch,
  id: 'import-partial',
  status: 'PARTIAL',
  total_rows: 4,
  processed_rows: 4,
  created: 1,
  failed: 3,
  errors: [
    { row: 3, code: 'INVALID_AMOUNT', message: 'El monto no es válido.' },
    { row: 0, code: 'INVALID_HEADERS', message: 'El archivo no contiene encabezados reconocibles.' },
  ],
};

const processingBatch: ImportBatch = {
  ...completedBatch,
  id: 'import-processing',
  status: 'PROCESSING',
  processed_rows: 1,
  created: 0,
  finished_at: null,
};

function installPreviewHandler(headers = ['Fecha', 'Importe', 'Tipo', 'Concepto', 'Categoría']) {
  server.use(http.post('*/api/v1/transactions/import/preview', () => HttpResponse.json({
    headers,
    sample_rows: [['2026-11-01', '15.00', 'Gasto', 'Almuerzo', 'Alimentación']],
  })));
}

async function uploadFile(name = 'movimientos.csv') {
  const user = userEvent.setup();
  const file = new File(['fecha,importe'], name, { type: 'text/csv' });
  await user.upload(screen.getByLabelText('Archivo Excel o CSV'), file);
  return user;
}

async function advanceToMapping(headers?: string[]) {
  if (headers) installPreviewHandler(headers);
  const user = await uploadFile();
  await user.click(screen.getByRole('button', { name: 'Analizar archivo' }));
  await screen.findByRole('heading', { name: 'Previsualiza y asigna las columnas' });
  return user;
}

async function submitValidMapping(user: ReturnType<typeof userEvent.setup>) {
  await user.click(screen.getByRole('button', { name: 'Importar movimientos' }));
}

beforeAll(async () => {
  await installNativeMultipartMocks();
});

afterAll(() => vi.unstubAllGlobals());

beforeEach(() => {
  resetFrontendState();
  localStorage.setItem('access_token', 'import-test-session');
});

describe('ImportWizard', () => {
  it('rechaza archivos con extensión no admitida', async () => {
    renderWithTestRouter(<ImportWizard />, { path: '/importar' });
    await screen.findByText('Selecciona tu archivo');
    const user = userEvent.setup({ applyAccept: false });
    const file = new File(['datos'], 'movimientos.txt', { type: 'text/plain' });
    await user.upload(screen.getByLabelText('Archivo Excel o CSV'), file);
    expect(screen.getByRole('alert')).toHaveTextContent('Selecciona un archivo .xlsx o .csv.');
  });

  it('rechaza archivos mayores de 5 MB', async () => {
    renderWithTestRouter(<ImportWizard />, { path: '/importar' });
    await screen.findByText('Selecciona tu archivo');
    const user = userEvent.setup();
    const file = new File([new Uint8Array(5 * 1024 * 1024 + 1)], 'movimientos.csv', { type: 'text/csv' });
    await user.upload(screen.getByLabelText('Archivo Excel o CSV'), file);
    expect(screen.getByRole('alert')).toHaveTextContent('no puede superar los 5 MB');
  });

  it('muestra error si falta un campo obligatorio del mapeo', async () => {
    renderWithTestRouter(<ImportWizard />, { path: '/importar' });
    await screen.findByText('Selecciona tu archivo');
    const user = await advanceToMapping(['Fecha', 'Importe']);
    expect(screen.getByText('2. Previsualización')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Importar movimientos' }));
    expect(screen.getByRole('alert')).toHaveTextContent('fecha, monto, tipo y concepto');
  });

  it('muestra el error de formato 422 devuelto por el preview', async () => {
    server.use(http.post('*/api/v1/transactions/import/preview', () => HttpResponse.json({
      error: { code: 'INVALID_FILE_FORMAT', message: 'El archivo no contiene encabezados válidos.', details: [] },
    }, { status: 422 })));
    renderWithTestRouter(<ImportWizard />, { path: '/importar' });
    await screen.findByText('Selecciona tu archivo');
    const user = await uploadFile();
    await user.click(screen.getByRole('button', { name: 'Analizar archivo' }));
    expect(await screen.findByText('El archivo no contiene encabezados válidos.')).toBeInTheDocument();
  });

  it('completa una importación y muestra el resultado', async () => {
    server.use(
      http.post('*/api/v1/transactions/import', () => HttpResponse.json({ ...completedBatch, status: 'PENDING' }, { status: 202 })),
      http.get('*/api/v1/transactions/import/:id', () => HttpResponse.json(completedBatch)),
    );
    renderWithTestRouter(<ImportWizard />, { path: '/importar' });
    await screen.findByText('Selecciona tu archivo');
    const user = await advanceToMapping();
    await submitValidMapping(user);
    expect(await screen.findByRole('heading', { name: 'Importación completada' })).toBeInTheDocument();
    expect(screen.getByText('Creados')).toBeInTheDocument();
    expect(screen.getByText('2', { selector: 'dd' })).toBeInTheDocument();
  });

  it('muestra errores y opción de volver a subir en una importación parcial', async () => {
    server.use(
      http.post('*/api/v1/transactions/import', () => HttpResponse.json({ ...partialBatch, status: 'PENDING' }, { status: 202 })),
      http.get('*/api/v1/transactions/import/:id', () => HttpResponse.json(partialBatch)),
    );
    renderWithTestRouter(<ImportWizard />, { path: '/importar' });
    await screen.findByText('Selecciona tu archivo');
    const user = await advanceToMapping();
    await submitValidMapping(user);
    expect(await screen.findByRole('heading', { name: 'Importación parcial' })).toBeInTheDocument();
    expect(screen.getByText(/Fila 3/)).toBeInTheDocument();
    expect(screen.queryByText(/Fila 0/)).not.toBeInTheDocument();
    expect(screen.getByText(/Solo se muestra una parte de los errores/)).toBeInTheDocument();
    expect(screen.getByText('El archivo no contiene encabezados reconocibles.')).toBeInTheDocument();
    expect(screen.getByText(/Puedes volver a subir el archivo/)).toBeInTheDocument();
  });

  it('limpia el error de importación al seleccionar otro archivo', async () => {
    server.use(http.post('*/api/v1/transactions/import', () => HttpResponse.json({
      error: { code: 'INVALID_MAPPING', message: 'Importación rechazada.', details: [] },
    }, { status: 422 })));
    renderWithTestRouter(<ImportWizard />, { path: '/importar' });
    await screen.findByText('Selecciona tu archivo');
    const user = await advanceToMapping();
    await submitValidMapping(user);
    expect(await screen.findByText('Importación rechazada.')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Volver' }));
    const replacement = new File(['otra,importacion'], 'otra.csv', { type: 'text/csv' });
    await user.upload(screen.getByLabelText('Archivo Excel o CSV'), replacement);
    expect(screen.queryByText('Importación rechazada.')).not.toBeInTheDocument();
  });

  it('muestra el error RATE_LIMITED cuando el backend responde 429', async () => {
    server.use(http.post('*/api/v1/transactions/import', () => HttpResponse.json({
      error: { code: 'RATE_LIMITED', message: 'Demasiadas solicitudes. Intenta en un momento.', details: [] },
    }, { status: 429 })));
    renderWithTestRouter(<ImportWizard />, { path: '/importar' });
    await screen.findByText('Selecciona tu archivo');
    const user = await advanceToMapping();
    await submitValidMapping(user);
    expect(await screen.findByText('Demasiadas solicitudes. Intenta en un momento.')).toBeInTheDocument();
  });

  it('recupera y muestra la importación activa tras un 409', async () => {
    let listCalls = 0;
    server.use(
      http.post('*/api/v1/transactions/import', () => HttpResponse.json({
        error: { code: 'IMPORT_IN_PROGRESS', message: 'Ya hay una importación en curso.', details: [] },
      }, { status: 409 })),
      http.get('*/api/v1/transactions/import', () => HttpResponse.json({
        data: listCalls++ === 0 ? [] : [processingBatch],
      })),
      http.get('*/api/v1/transactions/import/:id', () => HttpResponse.json(processingBatch)),
    );
    renderWithTestRouter(<ImportWizard />, { path: '/importar' });
    await screen.findByText('Selecciona tu archivo');
    const user = await advanceToMapping();
    await submitValidMapping(user);
    expect(await screen.findByRole('heading', { name: 'Importación en progreso' })).toBeInTheDocument();
    expect(screen.getByRole('progressbar')).toBeInTheDocument();
    await waitFor(() => expect(listCalls).toBeGreaterThan(1));
  });
});

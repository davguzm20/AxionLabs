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
  duplicated: 1,
  failed: 3,
  assigned_to_others: 2,
  errors: [
    { row: 3, code: 'INVALID_AMOUNT', message: 'El monto no es válido.' },
    { row: 0, code: 'INVALID_HEADERS', message: 'El archivo no contiene encabezados reconocibles.' },
  ],
};

const failedBatch: ImportBatch = {
  ...completedBatch,
  id: 'import-failed',
  status: 'FAILED',
  total_rows: 2,
  processed_rows: 2,
  created: 0,
  failed: 2,
  errors: [
    { row: 2, code: 'INVALID_AMOUNT', message: 'El monto no es válido.' },
    { row: 3, code: 'INVALID_DATE', message: 'La fecha no es válida.' },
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

const TEMPLATE_HEADERS = ['Fecha', 'Monto', 'Tipo', 'Concepto', 'Categoría', 'Monedero', 'Moneda'];
const TEMPLATE_ROW = ['2026-11-01', '15.00', 'Gasto', 'Almuerzo', 'Alimentación', 'Efectivo', 'PEN'];

function installPreviewHandler(headers = TEMPLATE_HEADERS) {
  server.use(http.post('*/api/v1/transactions/import/preview', () => HttpResponse.json({
    headers,
    sample_rows: [TEMPLATE_ROW],
  })));
}

async function uploadFile(name = 'movimientos.csv') {
  const user = userEvent.setup();
  const file = new File(['Fecha,Monto,Tipo,Concepto,Categoría,Monedero,Moneda'], name, { type: 'text/csv' });
  await user.upload(screen.getByLabelText('Archivo Excel o CSV'), file);
  return user;
}

async function advanceToPreview(
  headers = TEMPLATE_HEADERS,
  filename = 'movimientos.csv',
) {
  installPreviewHandler(headers);
  const user = await uploadFile(filename);
  await user.click(screen.getByRole('button', { name: 'Analizar archivo' }));
  await screen.findByRole('heading', { name: 'Previsualiza tus movimientos' });
  return user;
}

async function submitImport(user: ReturnType<typeof userEvent.setup>) {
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
  it('ofrece la descarga de la plantilla oficial', async () => {
    renderWithTestRouter(<ImportWizard />, { path: '/importar' });

    expect(await screen.findByRole('link', { name: 'Descargar plantilla de importación' }))
      .toHaveAttribute('href', '/KhipuBot_Plantilla_Importacion.xlsx');
  });

  it('rechaza archivos con extensión no admitida', async () => {
    renderWithTestRouter(<ImportWizard />, { path: '/importar' });
    await screen.findByText('Selecciona tu archivo');
    const user = userEvent.setup({ applyAccept: false });
    const file = new File(['datos'], 'movimientos.txt', { type: 'text/plain' });
    await user.upload(screen.getByLabelText('Archivo Excel o CSV'), file);
    expect(screen.getByRole('alert')).toHaveTextContent('Selecciona un archivo .xlsx o .csv.');
  });

  it('acepta un archivo XLSX para previsualizarlo', async () => {
    renderWithTestRouter(<ImportWizard />, { path: '/importar' });
    await screen.findByText('Selecciona tu archivo');
    await advanceToPreview(TEMPLATE_HEADERS, 'movimientos.xlsx');

    expect(await screen.findByRole('heading', { name: 'Previsualiza tus movimientos' })).toBeInTheDocument();
  });

  it('rechaza archivos mayores de 5 MB', async () => {
    renderWithTestRouter(<ImportWizard />, { path: '/importar' });
    await screen.findByText('Selecciona tu archivo');
    const user = userEvent.setup();
    const file = new File([new Uint8Array(5 * 1024 * 1024 + 1)], 'movimientos.csv', { type: 'text/csv' });
    await user.upload(screen.getByLabelText('Archivo Excel o CSV'), file);
    expect(screen.getByRole('alert')).toHaveTextContent('no puede superar los 5 MB');
  });

  it('rechaza Importe en lugar del encabezado Monto de la plantilla', async () => {
    renderWithTestRouter(<ImportWizard />, { path: '/importar' });
    await screen.findByText('Selecciona tu archivo');
    installPreviewHandler(['Fecha', 'Importe', 'Tipo', 'Concepto', 'Categoría', 'Monedero', 'Moneda']);
    const user = await uploadFile();
    await user.click(screen.getByRole('button', { name: 'Analizar archivo' }));

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'El archivo no respeta la plantilla de KhipuBot. Descarga la plantilla e inténtalo de nuevo.',
    );
    expect(screen.queryByRole('button', { name: 'Importar movimientos' })).not.toBeInTheDocument();
  });

  it('muestra la vista previa con encabezados y filas del archivo', async () => {
    renderWithTestRouter(<ImportWizard />, { path: '/importar' });
    await screen.findByText('Selecciona tu archivo');
    await advanceToPreview();

    expect(screen.getByRole('columnheader', { name: 'Fecha' })).toBeInTheDocument();
    expect(screen.getByRole('columnheader', { name: 'Monto' })).toBeInTheDocument();
    expect(screen.getByRole('cell', { name: 'Almuerzo' })).toBeInTheDocument();
  });

  it('deshabilita el análisis mientras espera la respuesta de vista previa', async () => {
    let releasePreview!: () => void;
    const previewPending = new Promise<void>((resolve) => { releasePreview = resolve; });
    server.use(http.post('*/api/v1/transactions/import/preview', async () => {
      await previewPending;
      return HttpResponse.json({
        headers: TEMPLATE_HEADERS,
        sample_rows: [TEMPLATE_ROW],
      });
    }));
    renderWithTestRouter(<ImportWizard />, { path: '/importar' });
    await screen.findByText('Selecciona tu archivo');
    const user = userEvent.setup();
    const analyzeButton = screen.getByRole('button', { name: 'Analizar archivo' });

    expect(analyzeButton).toBeDisabled();
    await user.upload(screen.getByLabelText('Archivo Excel o CSV'), new File(['datos'], 'movimientos.csv', { type: 'text/csv' }));
    expect(analyzeButton).toBeEnabled();
    await user.click(analyzeButton);
    expect(await screen.findByRole('button', { name: 'Leyendo archivo…' })).toBeDisabled();

    releasePreview();
    expect(await screen.findByRole('heading', { name: 'Previsualiza tus movimientos' })).toBeInTheDocument();
  });

  it('muestra EX1 si falta el encabezado Concepto', async () => {
    renderWithTestRouter(<ImportWizard />, { path: '/importar' });
    await screen.findByText('Selecciona tu archivo');
    installPreviewHandler(['Fecha', 'Monto', 'Tipo', 'Categoría', 'Monedero', 'Moneda']);
    const user = await uploadFile();
    await user.click(screen.getByRole('button', { name: 'Analizar archivo' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('El archivo no respeta la plantilla de KhipuBot.');
  });

  it('no envía el archivo si falta el encabezado Concepto', async () => {
    let importRequests = 0;
    server.use(http.post('*/api/v1/transactions/import', () => {
      importRequests += 1;
      return HttpResponse.json(completedBatch, { status: 202 });
    }));
    renderWithTestRouter(<ImportWizard />, { path: '/importar' });
    await screen.findByText('Selecciona tu archivo');
    installPreviewHandler(['Fecha', 'Monto', 'Tipo', 'Categoría', 'Monedero', 'Moneda']);
    const user = await uploadFile();
    await user.click(screen.getByRole('button', { name: 'Analizar archivo' }));

    expect(await screen.findByRole('alert')).toHaveTextContent('El archivo no respeta la plantilla de KhipuBot.');
    expect(importRequests).toBe(0);
  });

  it('rechaza encabezados repetidos en vez de mapear la misma columna más de una vez', async () => {
    let importRequests = 0;
    server.use(http.post('*/api/v1/transactions/import', () => {
      importRequests += 1;
      return HttpResponse.json(completedBatch, { status: 202 });
    }));
    renderWithTestRouter(<ImportWizard />, { path: '/importar' });
    await screen.findByText('Selecciona tu archivo');
    installPreviewHandler(['Fecha', 'Monto', 'Monto', 'Concepto', 'Categoría', 'Monedero', 'Moneda']);
    const user = await uploadFile();
    await user.click(screen.getByRole('button', { name: 'Analizar archivo' }));

    expect(await screen.findByRole('alert')).toHaveTextContent('El archivo no respeta la plantilla de KhipuBot.');
    expect(importRequests).toBe(0);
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
    const user = await advanceToPreview();
    await submitImport(user);
    expect(await screen.findByRole('heading', { name: 'Importación completada' })).toBeInTheDocument();
    expect(screen.getByText('Creados')).toBeInTheDocument();
    expect(screen.getByText('2', { selector: 'dd' })).toBeInTheDocument();
  });

  it('presenta las filas duplicadas separadas de los fallos', async () => {
    const duplicateBatch: ImportBatch = {
      ...completedBatch,
      created: 1,
      duplicated: 1,
      errors: [{ row: 3, code: 'DUPLICATE_ROW', message: 'Fila duplicada; no se creó un movimiento.' }],
    };
    server.use(
      http.post('*/api/v1/transactions/import', () => HttpResponse.json({ ...duplicateBatch, status: 'PENDING' }, { status: 202 })),
      http.get('*/api/v1/transactions/import/:id', () => HttpResponse.json(duplicateBatch)),
    );
    renderWithTestRouter(<ImportWizard />, { path: '/importar' });
    await screen.findByText('Selecciona tu archivo');
    const user = await advanceToPreview();
    await submitImport(user);

    expect(await screen.findByRole('heading', { name: 'Importación completada' })).toBeInTheDocument();
    expect(screen.getByText('Filas duplicadas')).toBeInTheDocument();
    expect(screen.getByText(/Fila 3 · DUPLICATE_ROW/)).toBeInTheDocument();
    expect(screen.getByText('Fallidos').parentElement).toHaveTextContent('0');
    expect(screen.getByText('No hay errores por fila.')).toBeInTheDocument();
  });

  it('muestra errores y opción de volver a subir en una importación parcial', async () => {
    server.use(
      http.post('*/api/v1/transactions/import', () => HttpResponse.json({ ...partialBatch, status: 'PENDING' }, { status: 202 })),
      http.get('*/api/v1/transactions/import/:id', () => HttpResponse.json(partialBatch)),
    );
    renderWithTestRouter(<ImportWizard />, { path: '/importar' });
    await screen.findByText('Selecciona tu archivo');
    const user = await advanceToPreview();
    await submitImport(user);
    expect(await screen.findByRole('heading', { name: 'Importación parcial' })).toBeInTheDocument();
    expect(screen.getByText(/Fila 3/)).toBeInTheDocument();
    expect(screen.queryByText(/Fila 0/)).not.toBeInTheDocument();
    expect(screen.getByText(/Solo se muestra una parte de los errores/)).toBeInTheDocument();
    expect(screen.getByText('El archivo no contiene encabezados reconocibles.')).toBeInTheDocument();
    expect(screen.getByText(/Puedes volver a subir el archivo/)).toBeInTheDocument();
    expect(screen.getByText('Duplicados').parentElement).toHaveTextContent('1');
    expect(screen.getByText('Asignados a Otros').parentElement).toHaveTextContent('2');
  });

  it('muestra errores detallados cuando fallan todas las filas', async () => {
    server.use(
      http.post('*/api/v1/transactions/import', () => HttpResponse.json({ ...failedBatch, status: 'PENDING' }, { status: 202 })),
      http.get('*/api/v1/transactions/import/:id', () => HttpResponse.json(failedBatch)),
    );
    renderWithTestRouter(<ImportWizard />, { path: '/importar' });
    await screen.findByText('Selecciona tu archivo');
    const user = await advanceToPreview();
    await submitImport(user);

    expect(await screen.findByRole('heading', { name: 'Importación fallida' })).toBeInTheDocument();
    expect(screen.getByText('El monto no es válido.')).toBeInTheDocument();
    expect(screen.getByText(/Fila 3 · INVALID_DATE/)).toBeInTheDocument();
    expect(screen.getByText('Fallidos').parentElement).toHaveTextContent('2');
  });

  it('limpia el error de importación al seleccionar otro archivo', async () => {
    server.use(http.post('*/api/v1/transactions/import', () => HttpResponse.json({
      error: { code: 'INVALID_MAPPING', message: 'Importación rechazada.', details: [] },
    }, { status: 422 })));
    renderWithTestRouter(<ImportWizard />, { path: '/importar' });
    await screen.findByText('Selecciona tu archivo');
    const user = await advanceToPreview();
    await submitImport(user);
    expect(await screen.findByText('Importación rechazada.')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Volver' }));
    const replacement = new File(['otra,importacion'], 'otra.csv', { type: 'text/csv' });
    await user.upload(screen.getByLabelText('Archivo Excel o CSV'), replacement);
    expect(screen.queryByText('Importación rechazada.')).not.toBeInTheDocument();
  });

  it('muestra el error RATE_LIMITED cuando el backend responde 429', async () => {
    server.use(http.post('*/api/v1/transactions/import', () => HttpResponse.json({
      error: { code: 'RATE_LIMITED', message: 'Has realizado demasiadas importaciones en poco tiempo. Inténtalo más tarde.', details: [] },
    }, { status: 429 })));
    renderWithTestRouter(<ImportWizard />, { path: '/importar' });
    await screen.findByText('Selecciona tu archivo');
    const user = await advanceToPreview();
    await submitImport(user);
    expect(await screen.findByText('Has realizado demasiadas importaciones en poco tiempo. Inténtalo más tarde.')).toBeInTheDocument();
  });

  it('muestra el mensaje 409 si no hay un lote activo que recuperar', async () => {
    server.use(http.post('*/api/v1/transactions/import', () => HttpResponse.json({
      error: { code: 'IMPORT_IN_PROGRESS', message: 'Ya hay una importación en curso.', details: [] },
    }, { status: 409 })));
    renderWithTestRouter(<ImportWizard />, { path: '/importar' });
    await screen.findByText('Selecciona tu archivo');
    const user = await advanceToPreview();

    await submitImport(user);

    expect(await screen.findByText('Ya hay una importación en curso.')).toBeInTheDocument();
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
    const user = await advanceToPreview();
    await submitImport(user);
    expect(await screen.findByRole('heading', { name: 'Importación en progreso' })).toBeInTheDocument();
    expect(screen.getByRole('progressbar')).toBeInTheDocument();
    expect(screen.getByText('Ya hay una importación en curso.')).toBeInTheDocument();
    await waitFor(() => expect(listCalls).toBeGreaterThan(1));
  });

  it('recupera el progreso de un lote al montar de nuevo y muestra su resultado final', async () => {
    let currentBatch = processingBatch;
    server.use(
      http.get('*/api/v1/transactions/import', () => HttpResponse.json({ data: [processingBatch] })),
      http.get('*/api/v1/transactions/import/:id', () => HttpResponse.json(currentBatch)),
    );
    const firstMount = renderWithTestRouter(<ImportWizard />, { path: '/importar' });

    expect(await screen.findByRole('heading', { name: 'Importación en progreso' })).toBeInTheDocument();
    expect(screen.getByRole('progressbar')).toHaveAttribute('aria-valuetext', '1 de 2 movimientos procesados');
    firstMount.unmount();

    renderWithTestRouter(<ImportWizard />, { path: '/importar' });
    expect(await screen.findByRole('heading', { name: 'Importación en progreso' })).toBeInTheDocument();
    expect(screen.getByRole('progressbar')).toHaveAttribute('aria-valuetext', '1 de 2 movimientos procesados');
    currentBatch = completedBatch;

    expect(await screen.findByRole('heading', { name: 'Importación completada' }, { timeout: 5000 })).toBeInTheDocument();
    expect(screen.getByText('Creados')).toBeInTheDocument();
    expect(screen.getByText('2', { selector: 'dd' })).toBeInTheDocument();
  });
});

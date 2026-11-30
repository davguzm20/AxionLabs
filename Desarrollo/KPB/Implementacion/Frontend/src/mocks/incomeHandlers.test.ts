import { beforeEach, describe, expect, it } from 'vitest';
import { resetFrontendState } from '../test/resetFrontendState';

const API = 'http://localhost/api/v1';
const headers = {
  Authorization: 'Bearer income-handler-test-token',
  'Content-Type': 'application/json',
};

beforeEach(() => {
  resetFrontendState();
  localStorage.setItem('access_token', 'income-handler-test-token');
});

describe('clasificación de ingresos en mocks', () => {
  it.each(['gané 200 en la lotería', 'gane 200 en la loteria'])(
    'marca como ingreso y deja sin categoría: %s',
    async (text) => {
      const previewResponse = await fetch(`${API}/extractions/text`, {
        method: 'POST',
        headers,
        body: JSON.stringify({ text }),
      });
      const preview = await previewResponse.json();
      expect(preview.extracted).toMatchObject({ type: 'INCOME', category: null });

      const confirmationResponse = await fetch(`${API}/transactions/text`, {
        method: 'POST',
        headers: { ...headers, 'Idempotency-Key': crypto.randomUUID() },
        body: JSON.stringify({ text }),
      });
      const confirmation = await confirmationResponse.json();
      expect(confirmation.transaction).toMatchObject({ type: 'INCOME', category: null });
    },
  );

  it('conserva como gasto un texto de gasto claro y su categoría', async () => {
    const response = await fetch(`${API}/extractions/text`, {
      method: 'POST',
      headers,
      body: JSON.stringify({ text: 'gasté 15 en menú' }),
    });

    const { extracted } = await response.json();
    expect(extracted.type).toBe('EXPENSE');
    expect(extracted.category).not.toBeNull();
  });
});

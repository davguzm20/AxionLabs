export type TransactionType = 'EXPENSE' | 'INCOME';

export type CategoryChoice = {
  id: string;
  name: string;
  icon?: string;
  type?: TransactionType;
  status?: string;
  source?: string;
};

export type ApiCategoryChoice = CategoryChoice;

export type BudgetAlert = {
  message: string;
  notification_id?: string;
  category?: { id: string; name: string };
  priority?: 'normal' | 'high' | string;
  threshold_percentage?: number;
  usage_percentage?: number;
  remaining?: string;
  currency?: 'PEN' | 'USD';
};

export type LegacyBudgetAlert = BudgetAlert & {
  severity?: 'warning' | 'danger';
};

export type WalletChoice = {
  id: string;
  name: string;
  currency: string;
  is_default?: boolean;
  status?: string;
};

export type TransactionDraft = {
  type: TransactionType;
  amount: string;
  currency: string;
  concept: string;
  transaction_date: string;
  category_id: string | null;
  wallet_id: string;
  merchant?: string | null;
  ruc?: string | null;
};

export type TransactionPreview = {
  preview_id: string;
  transcript?: string;
  ocr_text?: string;
  wallet_id?: string | null;
  extracted: {
    type: TransactionType;
    amount: string | null;
    currency: string;
    concept: string;
    merchant?: string | null;
    ruc?: string | null;
    transaction_date: string;
    wallet_id?: string | null;
    category: CategoryChoice | null;
  };
  confidence: number;
  requires_confirmation: true;
};

export type SavedTransactionResponse = {
  transaction: {
    id: string;
    type: TransactionType;
    amount: string;
    currency: string;
    concept: string;
    transaction_date: string;
    wallet_id: string;
    category: CategoryChoice | null;
  };
  wallet_name?: string;
  alerts: LegacyBudgetAlert[];
  budget_alert?: BudgetAlert | null;
};

export type Api10SavedTransaction = {
  id: string;
  type: 'expense' | 'income';
  amount: string;
  currency: string;
  concept: string;
  occurred_at: string;
  source?: string;
  wallet: { id: string; name: string };
  category: CategoryChoice | null;
};

export type Api10SavedTransactionResponse = {
  transaction: Api10SavedTransaction;
  confirmation_message?: string;
  balances?: {
    wallet: { id: string; balance: string };
    category: { id: string; spent_month: string } | null;
  };
  budget_alert: BudgetAlert | null;
};

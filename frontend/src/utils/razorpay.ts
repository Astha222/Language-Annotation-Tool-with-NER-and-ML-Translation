import { Platform } from 'react-native';

// Razorpay Checkout in the web app. The order (amount, currency) is made by our server; this only opens Razorpay's own payment
// window and hands back Razorpay's proof, which the server checks with its secret. No card or UPI detail ever reaches our code.

const SCRIPT_URL = 'https://checkout.razorpay.com/v1/checkout.js';

export interface RazorpayOrder {
  key_id: string;
  order_id: string;
  amount: number;          // paise
  currency: string;
  name: string;
  description: string;
  prefill?: { name?: string; email?: string };
  test_mode?: boolean;
}

export interface RazorpayProof {
  razorpay_order_id: string;
  razorpay_payment_id: string;
  razorpay_signature: string;
}

export const checkoutAvailable = (): boolean => Platform.OS === 'web' && typeof window !== 'undefined';

let loading: Promise<void> | null = null;

function loadScript(): Promise<void> {
  if ((window as any).Razorpay) return Promise.resolve();
  if (!loading) {
    loading = new Promise((resolve, reject) => {
      const s = document.createElement('script');
      s.src = SCRIPT_URL;
      s.async = true;
      s.onload = () => resolve();
      s.onerror = () => { loading = null; reject(new Error('Could not load Razorpay. Check the internet connection and try again.')); };
      document.body.appendChild(s);
    });
  }
  return loading;
}

/** Opens Razorpay Checkout. Resolves with Razorpay's proof, or null if the user closed the window without paying. */
export async function openCheckout(order: RazorpayOrder): Promise<RazorpayProof | null> {
  if (!checkoutAvailable()) throw new Error('Online payment works in the web app. Open the tool in a browser to pay.');
  await loadScript();
  return new Promise((resolve, reject) => {
    let settled = false;
    const rzp = new (window as any).Razorpay({
      key: order.key_id,
      order_id: order.order_id,
      amount: order.amount,
      currency: order.currency,
      name: order.name,
      description: order.description,
      prefill: order.prefill || {},
      theme: { color: '#7c3aed' },
      handler: (proof: RazorpayProof) => { settled = true; resolve(proof); },
      modal: { ondismiss: () => { if (!settled) resolve(null); } },
    });
    rzp.on('payment.failed', (resp: any) => {
      settled = true;
      try { rzp.close(); } catch { /* already closed */ }
      reject(new Error(resp?.error?.description || 'The payment failed. No money was taken; please try again.'));
    });
    rzp.open();
  });
}

const esc = (v: string) => v.replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c] as string));

/** A printable receipt for one paid installment, in a new browser tab (Print or Save as PDF from there). */
export function printReceipt(r: {
  username: string; plan: string; label: string; amount: number; paidAt: string; via: string; paymentId?: string | null; receiptNo: number;
}) {
  if (!checkoutAvailable()) return;
  const w = window.open('', '_blank');
  if (!w) return;
  const rows: [string, string][] = [
    ['Receipt no.', `RENT-${r.receiptNo}`],
    ['Account', `@${r.username}`],
    ['Plan', r.plan],
    ['For', r.label],
    ['Amount', `₹${r.amount.toFixed(2)}`],
    ['Paid on', r.paidAt],
    ['Paid by', r.via],
    ...(r.paymentId ? [['Razorpay payment ID', r.paymentId] as [string, string]] : []),
  ];
  w.document.write(`<!DOCTYPE html><html><head><meta charset="utf-8"><title>Receipt RENT-${r.receiptNo}</title>
<style>body{font-family:system-ui,sans-serif;max-width:560px;margin:40px auto;color:#1e1b4b}h1{font-size:20px;color:#6d28d9}
table{width:100%;border-collapse:collapse;margin-top:16px}td{padding:8px;border-bottom:1px solid #ede9fe;font-size:14px}
td:first-child{color:#6b5f8d;width:45%}button{margin-top:24px;padding:10px 18px;border:0;border-radius:8px;background:#7c3aed;color:#fff;font-weight:700}
@media print{button{display:none}}</style></head><body>
<h1>Language Annotation Tool: payment receipt</h1><table>${rows.map(([k, v]) => `<tr><td>${esc(k)}</td><td>${esc(v)}</td></tr>`).join('')}</table>
<button onclick="window.print()">Print / Save as PDF</button></body></html>`);
  w.document.close();
}

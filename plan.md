# Auto Spares Shop Management System: plan and brainstorm

## 1. Goal
A web system for an auto spare-parts shop. Customers browse and buy parts. The owner manages stock, suppliers and sales.
Layers: front end, back end, database (as in the original hand-written note).

## 2. Use cases and status
| # | Use case | Actor | Status |
|---|----------|-------|--------|
| 1 | Customer registration | Customer | Done |
| 2 | Login | Customer, Admin | Done |
| 3 | Search spare parts | Customer | Done |
| 4 | Check availability, add to cart | Customer | Done |
| 5 | Place order | Customer | Done |
| 6 | Make payment | Customer | Done (simulated) |
| 7 | Generate bill | System | Done (printable) |
| 8 | Manage inventory | Admin | Done |
| 9 | Manage suppliers | Admin | Done |
| 10 | Generate reports | Admin | Done |

Stack: Flask + SQLite + plain HTML/JS. Run with `python app.py`. Verified by `smoke_test.py`.

## 3. Known gaps in the current prototype
- No cart quantity editing (remove and re-add only).
- Stock is reduced at payment, not at order placement. Two customers can order the last unit; the second payment fails with an error.
- No order cancellation, and pending orders never expire.
- Password reset is missing, and there is no login rate limit.
- No CSRF protection; the secret key is a dev default.
- Reports have no date filter or export.
- Payment is simulated; there is no real gateway.
- Prices have no tax (GST) and no discounts.
- The front end is basic (no pagination, no images, limited mobile polish).

## 4. Brainstorm: recommendations (ranked)

### A. Quick wins (high value, low effort)
1. **Vehicle compatibility search.** Tag each part with make, model and year (for example "Swift 2018") and let customers filter by their vehicle. This is the most useful feature for a spares shop.
2. **GST and tax on the bill.** Per-part tax rate, shown line by line on the invoice with the shop's name and GSTIN.
3. **Cart quantity edit and stock reservation.** Edit the quantity in the cart; reserve stock when an order is placed and release it when the order is cancelled or expires.
4. **Order cancellation** for customers (while pending) and for admin.
5. **Reports upgrades.** Date range filter, CSV export, and a profit view (add a cost price to each part).
6. **Auto reorder list.** From the low-stock report, build a purchase list grouped by supplier.

### B. Medium effort
7. **Purchase orders to suppliers.** Create, send and receive purchase orders; receiving one adds stock. This closes the loop between use cases 8 and 9.
8. **Part images and categories tree**, plus part numbers (OEM and aftermarket cross-reference).
9. **Order status tracking.** Pending, paid, packed, delivered, with an optional home-delivery or store-pickup choice.
10. **Staff roles** (cashier, stock keeper, owner) with different permissions.
11. **Walk-in billing (POS mode).** The admin bills a counter customer without them having an account.
12. **Returns and refunds** for defective parts, linked to the bill.

### C. Larger ideas
13. **Real payments** (Razorpay or Stripe in test mode first).
14. **Notifications** by email or WhatsApp for order confirmation, low stock and payment receipts.
15. **Barcode or QR scanning** for stock-in and billing.
16. **Warranty tracking** per part, tied to the invoice.
17. **Move to PostgreSQL/MySQL** and add Docker if it is used by more than one person at once.
18. **Customer vehicle garage and service reminders** (for example "oil change due").

### D. Quality and security
- Hash and rate-limit logins, add CSRF tokens, and set a real `SECRET_KEY`.
- Add automated tests for each new feature (extend `smoke_test.py`).
- Add database backups (copy `shop.db` nightly).
- Validate inputs on the server (already done for the main routes).

## 5. Suggested roadmap
| Phase | Scope | Result |
|-------|-------|--------|
| 1 | Items 1, 2, 3, 4 (compatibility, GST, reservation, cancel) | Realistic shop workflow |
| 2 | Items 5, 6, 7 (reports, reorder, purchase orders) | Complete stock cycle |
| 3 | Items 9, 10, 11 (status, staff roles, POS) | Day-to-day shop use |
| 4 | Items 13, 14 and Section D | Production readiness |

## 6. Questions to decide
1. Is this for a single shop (one owner) or several branches?
2. Is this a college project (prototype is enough) or for a real shop (phase 4 needed)?
3. Does the shop sell for cars, two-wheelers, or both? (Affects compatibility data.)
4. Is GST billing needed?
5. Is online payment needed, or cash and UPI at the counter?

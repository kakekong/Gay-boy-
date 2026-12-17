import { Suspense, lazy } from "react";
import { Navigate, Route, Routes, useLocation } from "react-router-dom";
import { Loader2 } from "lucide-react";
import { Shell, ROLE_PAGE_ALLOWLIST, requiredRolesForPath } from "@/layouts/Shell";
import { CommandPalette } from "@/components/CommandPalette";
import { ErrorBoundary } from "@/components/ErrorBoundary";
import { useAuthStore } from "@/store/auth";
import { useLangStore, T } from "@/store/lang";

import LoginPage from "@/pages/Login";
import DashboardPage from "@/pages/Dashboard";
import CustomersPage from "@/pages/Customers";
import QuotationsPage from "@/pages/Quotations";
import ApprovalsPage from "@/pages/Approvals";

const CustomerDetailPage   = lazy(() => import("@/pages/CustomerDetail"));
const CockpitDetailPage    = lazy(() => import("@/pages/dashboards/CockpitDetail"));
const DeskDetailPage       = lazy(() => import("@/pages/dashboards/DeskDetail"));
const MyDetailPage         = lazy(() => import("@/pages/dashboards/MyDetail"));
const MoneyDetailPage      = lazy(() => import("@/pages/dashboards/MoneyDetail"));
const PaperworkDetailPage  = lazy(() => import("@/pages/dashboards/PaperworkDetail"));
const QuotationDetailPage  = lazy(() => import("@/pages/QuotationDetail"));
const CalendarPage         = lazy(() => import("@/pages/Calendar"));
const ChartOfAccountsPage  = lazy(() => import("@/pages/ChartOfAccounts"));
const GeneralJournalPage   = lazy(() => import("@/pages/GeneralJournal"));
const AccountLedgerPage    = lazy(() => import("@/pages/AccountLedger"));
const InvoiceDetailPage    = lazy(() => import("@/pages/InvoiceDetail"));
const CashBankPage         = lazy(() => import("@/pages/CashBank"));
const MasterDataPage       = lazy(() => import("@/pages/MasterData"));
const FixedAssetsPage      = lazy(() => import("@/pages/FixedAssets"));
const AssetDetailPage      = lazy(() => import("@/pages/AssetDetail"));
const BudgetsPage          = lazy(() => import("@/pages/Budgets"));
const ReportCataloguePage  = lazy(() => import("@/pages/ReportCatalogue"));
const SalesDetailPage = lazy(() => import("@/pages/SalesDetail"));
const FinanceCommissionsPage = lazy(() => import("@/pages/FinanceCommissions"));
const RecentLedgersPage    = lazy(() => import("@/pages/RecentLedgers"));
const EmployeesPage        = lazy(() => import("@/pages/Employees"));
const EmployeeDetailPage   = lazy(() => import("@/pages/EmployeeDetail"));
const SalaryPage           = lazy(() => import("@/pages/Salary"));
const InventoryPage        = lazy(() => import("@/pages/Inventory"));
const ChatPage             = lazy(() => import("@/pages/Chat"));
const MentionsPage         = lazy(() => import("@/pages/Mentions"));
const HelpPage             = lazy(() => import("@/pages/Help"));
const ReportsPage          = lazy(() => import("@/pages/Reports"));
const SalesTargetsPage     = lazy(() => import("@/pages/SalesTargets"));
const MyCommissionPage     = lazy(() => import("@/pages/MyCommission"));
const AuditLogPage         = lazy(() => import("@/pages/AuditLog"));
const SystemLogPage        = lazy(() => import("@/pages/SystemLog"));
const ProjectsPage         = lazy(() => import("@/pages/Projects"));
const ProjectDetailPage    = lazy(() => import("@/pages/ProjectDetail"));
const AttendancePage       = lazy(() => import("@/pages/Attendance"));
const AdminUsersPage       = lazy(() => import("@/pages/AdminUsers"));
const CustomerPortalPage   = lazy(() => import("@/pages/CustomerPortal"));
const SupplierPortalPage   = lazy(() => import("@/pages/SupplierPortal"));
const PaymentVerificationPage = lazy(() => import("@/pages/PaymentVerification"));
const PurchasingPage       = lazy(() => import("@/pages/Purchasing"));
const PurchaseOrdersPage      = lazy(() => import("@/pages/PurchaseOrders"));
const PurchaseOrderDetailPage = lazy(() => import("@/pages/PurchaseOrderDetail"));
const DeliveryOrderDetailPage = lazy(() => import("@/pages/DeliveryOrderDetail"));
const InventoryItemPage       = lazy(() => import("@/pages/InventoryItemDetail"));
const CustomerPOsPage         = lazy(() => import("@/pages/CustomerPOs"));
const CustomerPODetailPage    = lazy(() => import("@/pages/CustomerPODetail"));
const PORecapPage             = lazy(() => import("@/pages/PORecap"));
const OperationStagePage      = lazy(() => import("@/pages/OperationStage"));
const PurchasingStagePage     = lazy(() => import("@/pages/PurchasingStage"));
const PurchaseRequestDetailPage = lazy(() => import("@/pages/PurchaseRequestDetail"));
const SupplierDetailPage      = lazy(() => import("@/pages/SupplierDetail"));
const SupplierPriceRequestPage = lazy(() => import("@/pages/SupplierPriceRequestDetail"));
const OperationPage        = lazy(() => import("@/pages/Operation"));
const FinancePage          = lazy(() => import("@/pages/Finance"));
const FinancialReportsPage = lazy(() => import("@/pages/FinancialReports"));
const PriceRequestsPage    = lazy(() => import("@/pages/PriceRequests"));
const KpiPage              = lazy(() => import("@/pages/Kpi"));
const ExecutivePage        = lazy(() => import("@/pages/Executive"));
const AICommandCenter      = lazy(() => import("@/pages/AICommandCenter"));
const RoleGuidePage        = lazy(() => import("@/pages/RoleGuide"));
const AttachmentsAdminPage = lazy(() => import("@/pages/AttachmentsAdmin"));
const FeedbackPage         = lazy(() => import("@/pages/Feedback"));
const DataCleanupPage      = lazy(() => import("@/pages/DataCleanup"));
const DataImportPage       = lazy(() => import("@/pages/DataImport"));

function Protected({ children }: { children: JSX.Element }) {
  const token = useAuthStore((s) => s.accessToken);
  return token ? children : <Navigate to="/login" replace />;
}

/** Gate a route to specific roles; bounce others back to the dashboard. */
function RequireRole({ roles, children }: { roles: string[]; children: JSX.Element }) {
  const user = useAuthStore((s) => s.user);
  if (user && roles.includes(user.role)) return children;
  return <Navigate to="/" replace />;
}

// Enforce role-based page access at the route level, so a page hidden from the
// sidebar can't be reached by typing the URL. Three layers, in order:
//   1. Custom role / per-user page override → bypass these built-in caps.
//   2. Capped base roles (finance, purchasing) → restricted to their allowlist.
//   3. Every other base role → enforce the per-page `roles` from NAV_GROUPS
//      (the same list that gates the sidebar), so URL access matches the menu.
function RoleRouteGuard({ children }: { children: JSX.Element }) {
  const user = useAuthStore((s) => s.user);
  const location = useLocation();
  if (!user) return children;
  if (user.custom_role_pages && user.custom_role_pages.length) return children;
  const path = location.pathname;

  const allow = ROLE_PAGE_ALLOWLIST[user.role];
  if (allow) {
    const ok =
      path === "/help" ||
      allow.some((p) => path === p || path.startsWith(p + "/"));
    return ok ? children : <Navigate to={allow[0]} replace />;
  }

  const required = requiredRolesForPath(path);
  if (required && !required.includes(user.role)) {
    return <Navigate to="/" replace />;
  }
  return children;
}

function PageFallback() {
  return (
    <div className="min-h-[50vh] grid place-items-center text-ink-400">
      <div className="flex flex-col items-center gap-2">
        <Loader2 size={20} className="animate-spin" />
        <span className="text-xs uppercase tracking-wider">{T("Loading…")}</span>
      </div>
    </div>
  );
}

function PortalShell({ children }: { children: React.ReactNode }) {
  const user = useAuthStore((s) => s.user);
  const logout = useAuthStore((s) => s.logout);
  return (
    <div className="min-h-full bg-ink-50">
      <header className="h-14 bg-white border-b border-ink-200 px-4 lg:px-6 flex items-center sticky top-0 z-20">
        <div className="font-semibold text-sm">
          {user?.role === "customer" ? T("🏢 Customer portal") : T("🏭 Supplier portal")}
        </div>
        <div className="ml-auto flex items-center gap-3 text-sm">
          <span className="text-ink-600 hidden sm:inline">{user?.full_name}</span>
          <button
            onClick={() => logout()}
            className="px-3 py-1.5 rounded-lg border border-ink-200 bg-white hover:bg-ink-50 text-xs"
          >
            {T("Sign out")}</button>
        </div>
      </header>
      <main className="max-w-5xl mx-auto px-4 lg:px-8 py-6 lg:py-8">{children}</main>
    </div>
  );
}

function MainApp() {
  const user = useAuthStore((s) => s.user);
  const location = useLocation();
  if (user?.role === "customer") {
    return (
      <PortalShell>
        <ErrorBoundary resetKey={location.pathname}>
          <Suspense fallback={<PageFallback />}>
            <Routes>
              <Route path="/portal" element={<CustomerPortalPage />} />
              <Route path="/*" element={<Navigate to="/portal" replace />} />
            </Routes>
          </Suspense>
        </ErrorBoundary>
      </PortalShell>
    );
  }
  if (user?.role === "supplier") {
    return (
      <PortalShell>
        <ErrorBoundary resetKey={location.pathname}>
          <Suspense fallback={<PageFallback />}>
            <Routes>
              <Route path="/supplier-portal" element={<SupplierPortalPage />} />
              <Route path="/*" element={<Navigate to="/supplier-portal" replace />} />
            </Routes>
          </Suspense>
        </ErrorBoundary>
      </PortalShell>
    );
  }
  return (
    <Shell>
      <CommandPalette />
      <ErrorBoundary resetKey={location.pathname}>
        <Suspense fallback={<PageFallback />}>
          <RoleRouteGuard>
          <Routes>
          <Route path="/" element={<DashboardPage />} />
          <Route path="/cockpit/rep/:id" element={<RequireRole roles={["director", "manager"]}><CockpitDetailPage /></RequireRole>} />
          <Route path="/cockpit/:metric" element={<RequireRole roles={["director", "manager"]}><CockpitDetailPage /></RequireRole>} />
          <Route path="/desk/:metric" element={<RequireRole roles={["purchasing", "director", "manager"]}><DeskDetailPage /></RequireRole>} />
          <Route path="/money/:metric" element={<RequireRole roles={["finance", "director", "manager"]}><MoneyDetailPage /></RequireRole>} />
          <Route path="/paperwork/:metric" element={<RequireRole roles={["admin", "director", "manager"]}><PaperworkDetailPage /></RequireRole>} />
          <Route path="/my/:list" element={<RequireRole roles={["sales"]}><MyDetailPage /></RequireRole>} />
          <Route path="/customers" element={
            <RequireRole roles={["sales", "purchasing", "finance", "hr", "manager", "director"]}>
              <CustomersPage />
            </RequireRole>} />
          <Route path="/customers/:id" element={
            <RequireRole roles={["sales", "purchasing", "finance", "hr", "manager", "director"]}>
              <CustomerDetailPage />
            </RequireRole>} />
          <Route path="/price-requests" element={
            <RequireRole roles={["sales", "purchasing", "manager", "director"]}>
              <PriceRequestsPage />
            </RequireRole>} />
          <Route path="/quotations" element={<QuotationsPage />} />
          <Route path="/quotations/:id" element={<QuotationDetailPage />} />
          <Route path="/approvals" element={<ApprovalsPage />} />
          <Route path="/calendar" element={<CalendarPage />} />
          <Route path="/accounts" element={<ChartOfAccountsPage />} />
          {/* Buku Besar: one account walked, and the journal that writes it.
              Finance keeps the books; the director signs off on the company's
              numbers; a manager reads without writing. */}
          <Route path="/accounts/:accountNo/ledger" element={
            <RequireRole roles={["finance", "director", "manager"]}>
              <AccountLedgerPage /></RequireRole>} />
          <Route path="/cash-bank" element={
            <RequireRole roles={["finance", "director", "manager"]}>
              <CashBankPage /></RequireRole>} />
          <Route path="/journals" element={
            <RequireRole roles={["finance", "director", "manager"]}>
              <GeneralJournalPage /></RequireRole>} />
          <Route path="/master-data" element={
            <RequireRole roles={["finance", "director", "manager"]}>
              <MasterDataPage /></RequireRole>} />
          <Route path="/assets" element={
            <RequireRole roles={["finance", "director", "manager"]}>
              <FixedAssetsPage /></RequireRole>} />
          <Route path="/assets/:assetId" element={
            <RequireRole roles={["finance", "director", "manager"]}>
              <AssetDetailPage /></RequireRole>} />
          <Route path="/budgets" element={
            <RequireRole roles={["finance", "director", "manager"]}>
              <BudgetsPage /></RequireRole>} />
          <Route path="/report-catalogue" element={
            <RequireRole roles={["finance", "admin", "director", "manager"]}>
              <ReportCataloguePage /></RequireRole>} />
          <Route path="/recent-ledgers" element={<RequireRole roles={["finance", "director"]}><RecentLedgersPage /></RequireRole>} />
          <Route path="/employees" element={<EmployeesPage />} />
          <Route path="/employees/:id" element={<EmployeeDetailPage />} />
          <Route path="/salary" element={<SalaryPage />} />
          <Route path="/inventory" element={<InventoryPage />} />
          <Route path="/inventory/:id" element={<InventoryItemPage />} />
          <Route path="/chat" element={<ChatPage />} />
          <Route path="/mentions" element={<MentionsPage />} />
          <Route path="/help" element={<HelpPage />} />
          <Route path="/role-guide" element={<RoleGuidePage />} />
          <Route path="/attachments" element={<AttachmentsAdminPage />} />
          <Route path="/feedback" element={<RequireRole roles={["director"]}><FeedbackPage /></RequireRole>} />
          <Route path="/reports" element={<RequireRole roles={["director"]}><ReportsPage /></RequireRole>} />
          <Route path="/sales-targets" element={<SalesTargetsPage />} />
          <Route path="/my-commission" element={
            <RequireRole roles={["sales", "manager", "director"]}>
              <MyCommissionPage />
            </RequireRole>
          } />
          <Route path="/audit" element={<AuditLogPage />} />
          <Route path="/system-log" element={<RequireRole roles={["director"]}><SystemLogPage /></RequireRole>} />
          <Route path="/projects" element={<ProjectsPage />} />
          <Route path="/projects/:id" element={<ProjectDetailPage />} />
          <Route path="/attendance" element={<AttendancePage />} />
          <Route path="/admin/users" element={<AdminUsersPage />} />
          <Route path="/admin/cleanup" element={
            <RequireRole roles={["director"]}><DataCleanupPage /></RequireRole>} />
          <Route path="/admin/import" element={
            <RequireRole roles={["director"]}><DataImportPage /></RequireRole>} />
          <Route path="/purchasing" element={<PurchasingPage />} />
          <Route path="/purchasing/stage/:stage" element={<PurchasingStagePage />} />
          <Route path="/suppliers/:id" element={<SupplierDetailPage />} />
          <Route path="/purchasing/requests/:id" element={
            <RequireRole roles={["purchasing", "manager", "director"]}>
              <PurchaseRequestDetailPage /></RequireRole>} />
          <Route path="/purchasing/price-requests/:id" element={
            <RequireRole roles={["purchasing", "manager", "director"]}>
              <SupplierPriceRequestPage /></RequireRole>} />
          {/* Supplier orders are procurement's, and admin work the customer
              side — the backend refuses them too, but a route that renders a
              permission error is a worse answer than one that never opens.
              Finance is here for one field: a PO in dollars is a rupiah
              payment they make, and they own the rate that converts it. The
              backend refuses every other field from them. */}
          <Route path="/purchase-orders" element={
            <RequireRole roles={["purchasing", "manager", "director", "finance"]}>
              <PurchaseOrdersPage /></RequireRole>} />
          <Route path="/purchase-orders/:id" element={
            <RequireRole roles={["purchasing", "manager", "director", "finance"]}>
              <PurchaseOrderDetailPage /></RequireRole>} />
          {/* A delivery order's own screen. The desk that raises them, the
              two who release them, and finance who bills against them —
              sales never sees the deliveries table on the project either. */}
          <Route path="/deliveries/:id" element={
            <RequireRole roles={["admin", "finance", "manager", "director"]}>
              <DeliveryOrderDetailPage /></RequireRole>} />
          {/* An invoice's own screen — same audience as the desk that
              issues and signs one: admin raise them, finance sign them,
              management oversee. */}
          <Route path="/invoices/:id" element={
            <RequireRole roles={["admin", "finance", "manager", "director"]}>
              <InvoiceDetailPage /></RequireRole>} />
          <Route path="/customer-pos" element={<CustomerPOsPage />} />
          <Route path="/customer-pos/:id" element={<CustomerPODetailPage />} />
          <Route path="/po-recap" element={<PORecapPage />} />
          <Route path="/operation" element={<OperationPage />} />
          <Route path="/operation/stage/:stage" element={<OperationStagePage />} />
          <Route path="/finance" element={<FinancePage />} />
          <Route path="/finance/reports" element={
            <RequireRole roles={["finance", "admin", "manager", "director"]}>
              <FinancialReportsPage />
            </RequireRole>} />
          <Route path="/finance/payment-verification" element={<PaymentVerificationPage />} />
          {/* Rincian Penjualan Bersih Barang per Pelanggan: shows HPP and
              margin, so finance and management only. */}
          <Route path="/finance/sales-detail" element={
            <RequireRole roles={["finance", "manager", "director"]}>
              <SalesDetailPage />
            </RequireRole>} />
          {/* Commissions: every rep's jobs, the claims queue, and the amount
              finance sets on a job. Pay, so finance and management only. */}
          <Route path="/finance/commissions" element={
            <RequireRole roles={["finance", "manager", "director"]}>
              <FinanceCommissionsPage />
            </RequireRole>} />
          <Route path="/kpi" element={<RequireRole roles={["director"]}><KpiPage /></RequireRole>} />
          <Route path="/executive" element={<ExecutivePage />} />
          <Route path="/ai" element={<AICommandCenter />} />
        </Routes>
          </RoleRouteGuard>
      </Suspense>
      </ErrorBoundary>
    </Shell>
  );
}

export default function App() {
  // Remounting on a language change is what makes `T()` re-evaluate. It reads
  // the dictionary imperatively rather than through a hook — otherwise every
  // component holding a translated string would have to subscribe, including
  // the plain helper functions that aren't components at all. Switching
  // language is a rare, deliberate action, so paying a remount for it beats
  // threading a hook through forty screens.
  const lang = useLangStore((s) => s.lang);
  return (
    <Routes key={lang}>
      <Route path="/login" element={<LoginPage />} />
      <Route
        path="/*"
        element={<Protected><MainApp /></Protected>}
      />
    </Routes>
  );
}

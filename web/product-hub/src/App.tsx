import { useState } from "react";
import { NavLink, Route, Routes } from "react-router-dom";
import { clearToken, getToken } from "./api/client";
import TokenGate from "./components/TokenGate";
import DashboardPage from "./pages/DashboardPage";
import ProductListPage from "./pages/ProductListPage";
import CatalogExportPage from "./pages/CatalogExportPage";
import ProductDetailPage from "./pages/ProductDetailPage";
import ConflictListPage from "./pages/ConflictListPage";
import ConflictWizardPage from "./pages/ConflictWizardPage";
import WixReconciliationPage from "./pages/WixReconciliationPage";
import InventoryCutoverPage from "./pages/InventoryCutoverPage";
import ProductOnboardingPage from "./pages/ProductOnboardingPage";
import VariantOnboardingPage from "./pages/VariantOnboardingPage";
import OnboardingJobsPage from "./pages/OnboardingJobsPage";
import ProductDraftWizardPage from "./pages/ProductDraftWizardPage";

export default function App() {
  const [hasToken, setHasToken] = useState<boolean>(() => Boolean(getToken()));

  function handleUnauthorized() {
    setHasToken(false);
  }

  function handleLogout() {
    clearToken();
    setHasToken(false);
  }

  if (!hasToken) {
    return <TokenGate onSaved={() => setHasToken(true)} />;
  }

  return (
    <div className="app-shell">
      <header className="app-header">
        <span className="brand">XW Product Hub</span>
        <nav className="app-nav">
          <NavLink to="/" end>
            Dashboard
          </NavLink>
          <NavLink to="/products">Produkte</NavLink>
          <NavLink to="/conflicts">Konflikte</NavLink>
          <NavLink to="/inventory/cutover">Lager-Cutover</NavLink>
        </nav>
        <button className="link-button" onClick={handleLogout} type="button">
          Abmelden
        </button>
      </header>
      <main className="app-main">
        <Routes>
          <Route path="/" element={<DashboardPage onUnauthorized={handleUnauthorized} />} />
          <Route path="/products" element={<ProductListPage onUnauthorized={handleUnauthorized} />} />
          <Route path="/products/export" element={<CatalogExportPage onUnauthorized={handleUnauthorized} />} />
          <Route path="/onboarding-jobs" element={<OnboardingJobsPage onUnauthorized={handleUnauthorized} />} />
          <Route path="/onboarding-jobs/:eventId" element={<OnboardingJobsPage onUnauthorized={handleUnauthorized} />} />
          <Route path="/products/new" element={<ProductOnboardingPage onUnauthorized={handleUnauthorized} />} />
          <Route path="/products/wizard" element={<ProductDraftWizardPage onUnauthorized={handleUnauthorized} />} />
          <Route path="/products/:id/variants/new" element={<VariantOnboardingPage onUnauthorized={handleUnauthorized} />} />
          <Route
            path="/products/:id"
            element={<ProductDetailPage onUnauthorized={handleUnauthorized} />}
          />
          <Route path="/conflicts" element={<ConflictListPage onUnauthorized={handleUnauthorized} />} />
          <Route path="/conflicts/reconciliation/wix-only" element={<WixReconciliationPage onUnauthorized={handleUnauthorized} />} />
          <Route path="/conflicts/wizard" element={<ConflictWizardPage onUnauthorized={handleUnauthorized} />} />
          <Route path="/conflicts/:id" element={<ConflictWizardPage onUnauthorized={handleUnauthorized} />} />
          <Route path="/inventory/cutover" element={<InventoryCutoverPage onUnauthorized={handleUnauthorized} />} />
          <Route path="*" element={<p className="hint">Seite nicht gefunden.</p>} />
        </Routes>
      </main>
      <footer className="app-footer">
        Product Hub · Änderungen sind versioniert, auditiert und vor Channel-Syncs prüfbar.
      </footer>
    </div>
  );
}

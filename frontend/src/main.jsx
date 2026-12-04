import React, { useCallback, useEffect, useId, useMemo, useRef, useState } from 'react';
import { createRoot } from 'react-dom/client';
import {
  Activity, ArrowDownRight, ArrowUpRight, BarChart3, BrainCircuit, CalendarDays,
  Check, ChevronDown, Cloud, Database, Download, Filter, Globe, Info,
  LayoutDashboard, Moon, RefreshCw, Settings, ShoppingBag, Sun, Target, Upload,
  Users, Wallet, Boxes,
} from 'lucide-react';
import {
  Area, AreaChart, BarChart, Bar, CartesianGrid, Cell, Pie, PieChart,
  ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis,
  Line, LineChart,
} from 'recharts';
import './style.css';

const API = import.meta.env.VITE_API_URL
  || (import.meta.env.DEV ? 'http://127.0.0.1:8000/api' : '/api');
const MAX_UPLOAD_BATCH_BYTES = 256 * 1024 * 1024;
const MAX_UPLOAD_FILES = 20;
const SETTINGS_KEY = 'northstar-dashboard';
const formatNumber = value => new Intl.NumberFormat('en-US', {
  notation: 'compact',
  maximumFractionDigits: 1,
}).format(Number(value) || 0);
const formatCurrency = value => `£${formatNumber(value)}`;
const formatFullCurrency = value => `£${Number(value || 0).toLocaleString('en-GB', {
  minimumFractionDigits: 2,
  maximumFractionDigits: 2,
})}`;

const ACCENTS = {
  blue: { label: 'Ocean blue', ink: '#4568d9', colors: ['#7897ff', '#43c6ac', '#f6b85c', '#b49aff', '#f17f9a'] },
  teal: { label: 'Sea glass', ink: '#007d70', colors: ['#12a594', '#5278e8', '#e3a72f', '#bd70cf', '#e77478'] },
  violet: { label: 'Violet', ink: '#704bc4', colors: ['#9167f2', '#34b8a2', '#e4a941', '#4f9bd9', '#ec729b'] },
  sunset: { label: 'Sunset', ink: '#b9521e', colors: ['#ed8b48', '#547ce5', '#19a98e', '#b06fda', '#de637f'] },
};
const FORECAST_MODEL_COLORS = {
  linear_regression: '#7897ff',
  prophet: '#43c6ac',
  xgboost: '#f6b85c',
};
const EMPTY_DASHBOARD_DATA = {
  overview: null, trend: [], products: [], regions: [], categories: [], segments: [], rfm: [], forecast: [], comparison: null, filters: null,
};

const TERM_HELP = {
  Revenue: 'Sales value after subtracting the value of returned items. Values are in GBP.',
  Orders: 'Distinct invoices containing at least one positive-quantity purchase.',
  'Active customers': 'Distinct customer IDs with at least one purchase in the active dataset.',
  'Average order value': 'Net revenue divided by the number of purchasing orders.',
  'Revenue change': 'Revenue change compared with the immediately preceding date range, when one is selected.',
  'Units sold': 'Net quantity after subtracting returned quantities.',
  'Product performance': 'Products ranked by their net revenue in the currently selected dataset and filters.',
  Region: 'The dataset’s geographic field. In the UCI data this is the customer’s country.',
  Category: 'A product grouping. Since the UCI source has no category field, its product families are inferred heuristically from descriptions.',
  'Revenue trend': 'Net sales revenue grouped by month, quarter, or week.',
  'Customer segments': 'Groups based on RFM: recency, frequency, and monetary value.',
  RFM: 'A customer analysis method: recency is days since the last purchase, frequency is distinct purchase invoices, and monetary value is net customer revenue.',
  Recency: 'Days since the customer’s most recent purchase. A lower number is more recent.',
  Frequency: 'Number of distinct purchasing invoices for a customer.',
  'Monetary value': 'The customer’s net revenue, including retained returns.',
  Forecast: 'Monthly estimates from Linear Regression, Prophet, and XGBoost, compared using a chronological historical holdout.',
  'Forecast range': 'A simple range around the baseline estimate, not a statistical confidence interval.',
  'High-value customers': 'Customers ranked by net monetary value in the active dataset.',
  'Data management': 'Upload a CSV or Excel sales file to replace the active dataset for this backend session.',
  'Dataset refresh': 'Reload all dashboard metrics and charts from the currently active dataset.',
  'Reset filters': 'Clear region, category, and period filters and rerun every analysis on the current dataset.',
  Period: 'Limit all dashboard metrics and visualizations to one week, month, or quarter, based on the selected time grain.',
  'Time grain': 'Choose weekly, monthly, or quarterly grouping. The period filter updates to match this choice.',
  'Color theme': 'Choose a dark or light appearance. Your choice is saved in this browser.',
  'Accent colors': 'Choose the colors used by the dashboard charts and highlights.',
  'Layout density': 'Choose tighter or more spacious card and chart spacing.',
};

function readSetting(name, allowedValues, fallback) {
  const saved = localStorage.getItem(`${SETTINGS_KEY}.${name}`);
  return allowedValues.includes(saved) ? saved : fallback;
}

function InfoTip({ term, children }) {
  const description = children || TERM_HELP[term];
  const tooltipId = useId();
  if (!description) return null;

  return (
    <span className="info-tip">
      <button
        type="button"
        className="info-button"
        aria-label={`About ${term}`}
        aria-describedby={tooltipId}
      >
        <Info size={13} aria-hidden="true" />
      </button>
      <span
        className="info-popover"
        id={tooltipId}
        role="tooltip"
      >
        <b>{term}</b>
        {description}
      </span>
    </span>
  );
}

function SectionHeading({ title, subtitle, tip, icon }) {
  return (
    <div className="panelhead">
      <div>
        <h2>{title} {tip && <InfoTip term={tip} />}</h2>
        {subtitle && <p>{subtitle}</p>}
      </div>
      {icon}
    </div>
  );
}

function ChartTooltip({ active, payload, label, currency = false, valueType = 'auto' }) {
  if (!active || !payload?.length) return null;

  const first = payload[0];
  const point = first.payload || {};
  const segmentName = point.segment || point.category || point.product || label || first.name;
  const formatTooltipValue = (value, mode = 'number') => {
    if (value == null || value === '') return '—';
    const numeric = Number(value);
    if (!Number.isFinite(numeric)) return '—';
    if (mode === 'currency') return formatFullCurrency(numeric);
    if (mode === 'percent') return `${numeric.toFixed(2)}%`;
    if (mode === 'multiplier') return `${numeric.toFixed(2)}×`;
    return numeric.toLocaleString();
  };
  const isSegmentSummary = point.segment && point.customers != null && point.revenue != null;

  return (
    <div className="chart-tooltip">
      <strong>{segmentName || label}</strong>
      {isSegmentSummary ? (
        <>
          <div><span>Customers</span><b>{formatTooltipValue(point.customers)}</b></div>
          <div><span>Revenue</span><b>{formatTooltipValue(point.revenue, 'currency')}</b></div>
        </>
      ) : payload.map((item, index) => (
        <div key={`${item.name}-${index}`}>
          <span>{payload.length > 1 ? item.name : label || item.name}</span>
          <b>{formatTooltipValue(
            item.dataKey && item.payload?.[item.dataKey] != null ? item.payload[item.dataKey] : item.value,
            valueType !== 'auto'
              ? valueType
              : currency || /revenue|forecast|lower|upper|monetary|linear_regression|prophet|xgboost|mae|rmse|bias/i.test(item.dataKey || item.name)
                ? 'currency'
                : /mape|smape|wape/i.test(item.dataKey || item.name)
                  ? 'percent'
                  : /mase/i.test(item.dataKey || item.name) ? 'multiplier' : 'number',
          )}</b>
        </div>
      ))}
    </div>
  );
}

function App() {
  const [data, setData] = useState(EMPTY_DASHBOARD_DATA);
  const [region, setRegion] = useState('All');
  const [category, setCategory] = useState('All');
  const [dataSource, setDataSource] = useState(() => {
    const savedSource = readSetting('source', ['local', 'duckdb', 'snowflake'], import.meta.env.PROD ? 'duckdb' : 'local');
    return import.meta.env.PROD && savedSource === 'local' ? 'duckdb' : savedSource;
  });
  const [period, setPeriod] = useState('All');
  const [periodRange, setPeriodRange] = useState(null);
  const [grain, setGrain] = useState('month');
  const [loading, setLoading] = useState(true);
  const [uploading, setUploading] = useState(false);
  const [error, setError] = useState('');
  const [mode, setMode] = useState('demo');
  const [connectionInfo, setConnectionInfo] = useState(null);
  const [datasetInfo, setDatasetInfo] = useState(null);
  const [uploadMessage, setUploadMessage] = useState(null);
  const [refreshKey, setRefreshKey] = useState(0);
  const sectionIds = ['overview', 'products', 'customers', 'forecast', 'data', 'insights', 'settings'];
  const [activeSection, setActiveSection] = useState(() => {
    const section = window.location.hash.slice(1);
    return sectionIds.includes(section) ? section : 'overview';
  });
  const [hoveredSegment, setHoveredSegment] = useState(null);
  const [theme, setTheme] = useState(() => readSetting('theme', ['dark', 'light'], 'dark'));
  const [accent, setAccent] = useState(() => readSetting('accent', Object.keys(ACCENTS), 'blue'));
  const [density, setDensity] = useState(() => readSetting('density', ['comfortable', 'compact'], 'comfortable'));
  const requestId = useRef(0);

  const chartColors = ACCENTS[accent].colors;
  const refresh = useCallback(async () => {
    const request = ++requestId.current;
    setLoading(true);
    setError('');
    const common = new URLSearchParams({ region, category, source: dataSource });
    if (periodRange) {
      common.set('start', periodRange.start);
      common.set('end', periodRange.end);
    }

    try {
      const [
        overview, trend, products, regions, categories, segments, rfm, forecast, comparison, filters, health, datasetInfo,
      ] = await Promise.all([
        fetchJson(`/overview?${common}`),
        fetchJson(`/revenue-trend?${common}&grain=${encodeURIComponent(grain)}`),
        fetchJson(`/products?${common}`),
        fetchJson(`/regions?${common}`),
        fetchJson(`/categories?${common}`),
        fetchJson(`/segments?${common}`),
        fetchJson(`/rfm?${common}&limit=8`),
        fetchJson(`/forecast?${common}&horizon=6&grain=${encodeURIComponent(grain)}`),
        fetchJson(`/forecast-comparison?${common}&horizon=6`),
        fetchJson(`/filters?${common}&grain=${encodeURIComponent(grain)}`),
        fetchJson(`/health?source=${encodeURIComponent(dataSource)}`),
        fetchJson(`/dataset-info?source=${encodeURIComponent(dataSource)}`),
      ]);

      if (request !== requestId.current) return;
      setData({ overview, trend, products, regions, categories, segments, rfm, forecast, comparison, filters });
      setMode(health.mode);
      setConnectionInfo(health);
      setDatasetInfo(datasetInfo);
    } catch (requestError) {
      if (request === requestId.current) {
        setError(`Could not load dashboard data: ${requestError.message}`);
      }
    } finally {
      if (request === requestId.current) setLoading(false);
    }
  }, [region, category, dataSource, period, periodRange, grain]);

  useEffect(() => {
    void refresh();
  }, [refresh, refreshKey]);

  useEffect(() => {
    localStorage.setItem(`${SETTINGS_KEY}.theme`, theme);
    localStorage.setItem(`${SETTINGS_KEY}.accent`, accent);
    localStorage.setItem(`${SETTINGS_KEY}.density`, density);
    localStorage.setItem(`${SETTINGS_KEY}.source`, dataSource);
  }, [theme, accent, density, dataSource]);

  useEffect(() => {
    const handleHistoryNavigation = () => {
      const section = window.location.hash.slice(1);
      setActiveSection(sectionIds.includes(section) ? section : 'overview');
    };
    window.addEventListener('popstate', handleHistoryNavigation);
    return () => window.removeEventListener('popstate', handleHistoryNavigation);
  }, []);

  useEffect(() => {
    window.scrollTo(0, 0);
    setHoveredSegment(null);
  }, [activeSection]);

  const topSegment = useMemo(
    () => [...data.segments].sort((a, b) => b.revenue - a.revenue)[0],
    [data.segments],
  );
  const topRegion = data.regions[0];
  const topProduct = data.products[0];
  const topCategory = data.categories[0];
  const comparisonEvaluation = data.comparison?.evaluation || [];
  const comparisonMetrics = metricNames => metricNames.map(({ label, key }) => ({
    metric: label,
    ...Object.fromEntries(comparisonEvaluation.map(model => [model.key, model[key]])),
  }));
  const absoluteErrorMetrics = comparisonMetrics([
    { label: 'MAE', key: 'mae' },
    { label: 'RMSE', key: 'rmse' },
  ]);
  const relativeErrorMetrics = comparisonMetrics([
    { label: 'WAPE', key: 'wape' },
    { label: 'sMAPE', key: 'smape' },
  ]);
  const bestForecastModel = data.comparison?.evaluation
    ?.find(model => model.key === data.comparison.best_model)?.model;

  function navigateToSection(event, section) {
    event.preventDefault();
    window.history.pushState(null, '', `#${section}`);
    setActiveSection(section);
  }

  async function handleUpload(event) {
    const input = event.currentTarget;
    const files = Array.from(input.files || []);
    if (!files.length) return;
    if (import.meta.env.PROD && files.length > MAX_UPLOAD_FILES) {
      setUploadMessage({ type: 'error', text: `Upload no more than ${MAX_UPLOAD_FILES} files at once.` });
      input.value = '';
      return;
    }
    if (import.meta.env.PROD && files.reduce((total, file) => total + file.size, 0) > MAX_UPLOAD_BATCH_BYTES) {
      setUploadMessage({ type: 'error', text: 'The combined upload size cannot exceed 256 MiB.' });
      input.value = '';
      return;
    }

    setUploading(true);
    setUploadMessage(null);
    setError('');
    const form = new FormData();
    files.forEach(file => form.append('file', file));

    try {
      let result;
      if (import.meta.env.PROD) {
        const blobFiles = [];
        for (const file of files) {
          const filename = file.name.replace(/[\\/]/g, '_');
          const pathname = `uploads/${crypto.randomUUID()}/${filename}`;
          const signedUpload = await fetchJson('/blob-upload', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ pathname }),
          });
          const blobResponse = await fetch(signedUpload.url, {
            method: 'PUT',
            headers: { 'Content-Type': signedUpload.contentType },
            body: file,
          });
          if (!blobResponse.ok) {
            const message = (await blobResponse.text()).trim().slice(0, 200);
            throw new Error(`Private Blob upload failed (${blobResponse.status}): ${message || blobResponse.statusText}`);
          }
          blobFiles.push({ pathname, filename });
        }
        result = await fetchJson('/upload-from-blob', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ files: blobFiles }),
        });
      } else {
        result = await fetchJson('/upload', { method: 'POST', body: form });
      }

      requestId.current += 1;
      setRegion('All');
      setCategory('All');
      setDataSource('local');
      setPeriod('All');
      setPeriodRange(null);
      setGrain('month');
      setUploadMessage({
        type: 'success',
        text: `${result.dataset}: ${result.rows.toLocaleString()} usable rows loaded. Refreshing all dashboard analysis.`,
      });
      setRefreshKey(key => key + 1);
    } catch (uploadError) {
      setUploadMessage({ type: 'error', text: uploadError.message });
    } finally {
      setUploading(false);
      input.value = '';
    }
  }

  function resetFilters() {
    setRegion('All');
    setCategory('All');
    setPeriod('All');
    setPeriodRange(null);
    setGrain('month');
    setRefreshKey(key => key + 1);
  }

  async function refreshDashboard() {
    if (dataSource === 'snowflake') {
      setLoading(true);
      setError('');
      try {
        await fetchJson('/snowflake/reload', { method: 'POST' });
      } catch (requestError) {
        setError(`Could not refresh Snowflake data: ${requestError.message}`);
        setLoading(false);
        return;
      }
    }
    setRefreshKey(key => key + 1);
  }

  function changeDataSource(event) {
    const source = event.target.value;
    setDataSource(source);
    setData(EMPTY_DASHBOARD_DATA);
    setConnectionInfo(null);
    setDatasetInfo(null);
    setError('');
    setLoading(true);
  }

  function resetSettings() {
    setTheme('dark');
    setAccent('blue');
    setDensity('comfortable');
  }

  const rootStyle = {
    '--accent': theme === 'light' ? ACCENTS[accent].ink : chartColors[0],
    '--accent-soft': theme === 'light' ? `${ACCENTS[accent].ink}18` : `${chartColors[0]}24`,
    '--chart-grid': theme === 'dark' ? '#253044' : '#dfe5ee',
  };
  const pageMeta = {
    overview: ['Overall Dashboard', 'A filtered snapshot of sales, customers, and commercial performance.'],
    products: ['Product Performance', 'Compare product and inferred category revenue, units, and orders.'],
    customers: ['Customer Intelligence', 'Explore customer segments and ranked customer value.'],
    forecast: ['Revenue Forecast', 'Review the filtered historical trend and baseline projection.'],
    data: ['Data Management', 'Upload and analyze a sales dataset for this session.'],
    insights: ['Business Insights', 'Key findings from the currently selected region, category, and period.'],
    settings: ['Settings', 'Personalize the dashboard appearance.'],
  }[activeSection];
  const dateRange = periodRange
    ? `${periodRange.start} — ${periodRange.end}`
    : `${data.filters?.min_date || '—'} — ${data.filters?.max_date || '—'}`;
  const periodUnit = grain === 'week' ? 'weeks' : grain === 'quarter' ? 'quarters' : 'months';

  return (
    <div className="app" data-theme={theme} data-density={density} style={rootStyle}>
      <aside className="sidebar">
        <div className="brand">
          <div className="brandmark"><BarChart3 size={21} /></div>
          <div><b>Northstar</b><span>DATA INTELLIGENCE</span></div>
        </div>
        <div className="workspace"><span className="ws-dot" /> SALES OPERATIONS <ChevronDown size={13} /></div>
        <div className="navlabel">WORKSPACE</div>
        <nav aria-label="Dashboard sections">
          <a href="#overview" onClick={event => navigateToSection(event, 'overview')} className={activeSection === 'overview' ? 'active' : ''} aria-current={activeSection === 'overview' ? 'page' : undefined}>
            <LayoutDashboard size={17} /> Overall Dashboard
          </a>
          <a href="#products" onClick={event => navigateToSection(event, 'products')} className={activeSection === 'products' ? 'active' : ''} aria-current={activeSection === 'products' ? 'page' : undefined}>
            <ShoppingBag size={17} /> Product Performance
          </a>
          <a href="#customers" onClick={event => navigateToSection(event, 'customers')} className={activeSection === 'customers' ? 'active' : ''} aria-current={activeSection === 'customers' ? 'page' : undefined}>
            <Users size={17} /> Customer Intelligence
          </a>
          <a href="#forecast" onClick={event => navigateToSection(event, 'forecast')} className={activeSection === 'forecast' ? 'active' : ''} aria-current={activeSection === 'forecast' ? 'page' : undefined}>
            <Target size={17} /> Revenue Forecast
          </a>
        </nav>
        <div className="navlabel">PLATFORM</div>
        <nav aria-label="Platform sections">
          <a href="#data" onClick={event => navigateToSection(event, 'data')} className={activeSection === 'data' ? 'active' : ''} aria-current={activeSection === 'data' ? 'page' : undefined}>
            <Database size={17} /> Data Management
          </a>
          <a href="#insights" onClick={event => navigateToSection(event, 'insights')} className={activeSection === 'insights' ? 'active' : ''} aria-current={activeSection === 'insights' ? 'page' : undefined}>
            <BrainCircuit size={17} /> Business Insights
          </a>
          <a href="#settings" onClick={event => navigateToSection(event, 'settings')} className={activeSection === 'settings' ? 'active' : ''} aria-current={activeSection === 'settings' ? 'page' : undefined}>
            <Settings size={17} /> Settings
          </a>
        </nav>
        <div className="sidebottom">
          <div className="livecard">
            <div className="livehead"><span className="live-dot" /> SYSTEM STATUS</div>
            <b>{error ? 'Analytics needs attention' : 'Analytics operational'}</b>
            <small>Data source: {dataSource === 'snowflake'
              ? 'Snowflake'
              : dataSource === 'duckdb'
                ? `${connectionInfo?.connected ? 'DuckDB connected' : 'DuckDB'}${connectionInfo?.database ? ` · ${connectionInfo.database}` : ''}`
                : mode === 'uci_dataset' ? 'UCI Online Retail II' : 'Uploaded dataset'}</small>
          </div>
          <div className="user">
            <div className="avatar">SA</div>
            <div><b>Sales Analytics</b><small>Administrator</small></div>
          </div>
        </div>
      </aside>

      <main className="main">
        <header className="topbar">
          <div>
            <div className="crumb">Analytics <span>/</span> {pageMeta[0]}</div>
            <h1>{pageMeta[0]}</h1>
            <p className="subhead">{pageMeta[1]}</p>
          </div>
          <div className="topactions">
            <label className="source-select">
              <Database size={14} aria-hidden="true" />
              <span className="sr-only">Dashboard data source</span>
              <select value={dataSource} onChange={changeDataSource} disabled={loading || uploading} aria-label="Dashboard data source">
                <option value="local">Local dataset</option>
                <option value="duckdb">DuckDB (Local)</option>
                <option value="snowflake">Snowflake</option>
              </select>
            </label>
            <span className={`mode ${dataSource !== 'local' || mode === 'uci_dataset' ? 'cloud' : 'demo'}`}>
              <span /> {dataSource === 'snowflake'
                ? 'SNOWFLAKE'
                : dataSource === 'duckdb'
                  ? connectionInfo?.connected ? `DUCKDB · ${connectionInfo.database}` : 'DUCKDB'
                  : mode === 'uci_dataset' ? 'UCI ONLINE RETAIL II' : 'UPLOADED DATA'}
            </span>
            <button
              className={`iconbtn ${loading ? 'is-loading' : ''}`}
              type="button"
              onClick={refreshDashboard}
              disabled={loading || uploading}
              aria-label="Refresh all dashboard analysis"
              title="Refresh all dashboard analysis"
            >
              <RefreshCw size={17} />
            </button>
            <button className="export" type="button" onClick={() => window.open(`${API}/export?source=${encodeURIComponent(dataSource)}`, '_blank', 'noopener,noreferrer')}>
              <Download size={15} /> Export data
            </button>
          </div>
        </header>

        <div className="filterbar">
          <div className="filtertitle"><Filter size={15} /> FILTERS</div>
          <div className="filter-field">
            <div className="filter-label"><label htmlFor="region-filter">REGION</label><InfoTip term="Region" /></div>
            <select id="region-filter" value={region} onChange={event => setRegion(event.target.value)} aria-label="Filter by region">
              {(data.filters?.regions || ['All']).map(value => <option key={value} value={value}>{value}</option>)}
            </select>
          </div>
          <div className="filter-field">
            <div className="filter-label"><label htmlFor="category-filter">CATEGORY</label><InfoTip term="Category" /></div>
            <select id="category-filter" value={category} onChange={event => setCategory(event.target.value)} aria-label="Filter by category">
              {(data.filters?.categories || ['All']).map(value => <option key={value} value={value}>{value}</option>)}
            </select>
          </div>
          <div className="filter-field">
            <div className="filter-label"><label htmlFor="grain-filter">TIME GRAIN</label><InfoTip term="Time grain" /></div>
            <select id="grain-filter" value={grain} onChange={event => {
              setGrain(event.target.value);
              setPeriod('All');
              setPeriodRange(null);
            }} aria-label="Filter by time interval">
              <option value="week">Weekly</option>
              <option value="month">Monthly</option>
              <option value="quarter">Quarterly</option>
            </select>
          </div>
          <div className="filter-field">
            <div className="filter-label"><label htmlFor="period-filter">PERIOD</label><InfoTip term="Period" /></div>
            <select id="period-filter" value={period} onChange={event => {
              const value = event.target.value;
              const selected = data.filters?.periods?.find(item => item.value === value);
              setPeriod(value);
              setPeriodRange(selected ? { start: selected.start, end: selected.end } : null);
            }} aria-label={`Filter by ${grain}`}>
              <option value="All">All {periodUnit}</option>
              {(data.filters?.periods || []).map(item => <option key={item.value} value={item.value}>{item.label}</option>)}
            </select>
          </div>
          <div className="datehint"><CalendarDays size={15} /> {dateRange}</div>
          <div className="clear-wrap">
            <button className="clear" type="button" onClick={resetFilters} disabled={uploading}>Reset filters</button>
            <InfoTip term="Reset filters" />
          </div>
        </div>

        {error && <div className="error" role="alert">{error}</div>}
        {loading && !data.overview ? (
          <div className="loading" role="status">Loading sales intelligence…</div>
        ) : data.overview && (
          <section className="dashboard-page" id={activeSection} aria-label={pageMeta[0]}>
            {activeSection === 'overview' && (
              <>
                <section className="kpis" aria-label="Key performance indicators">
                  <Kpi icon={<Wallet />} label="TOTAL REVENUE" term="Revenue" value={formatCurrency(data.overview.revenue)}
                    note={data.overview.revenue_change_pct != null
                      ? `${data.overview.revenue_change_pct >= 0 ? '+' : ''}${data.overview.revenue_change_pct}% vs previous period`
                      : 'All available periods'} positive={(data.overview.revenue_change_pct || 0) >= 0} />
                  <Kpi icon={<ShoppingBag />} label="TOTAL ORDERS" term="Orders" value={formatNumber(data.overview.orders)}
                    note={`${formatNumber(data.overview.units_sold)} units sold`} />
                  <Kpi icon={<Users />} label="ACTIVE CUSTOMERS" term="Active customers" value={formatNumber(data.overview.customers)}
                    note="Unique purchasing customers" />
                  <Kpi icon={<Target />} label="AVERAGE ORDER VALUE" term="Average order value" value={formatCurrency(data.overview.average_order_value)}
                    note="Net revenue per order" />
                </section>
                <section className="grid2">
                  <div className="panel">
                    <SectionHeading title="Revenue over time" subtitle="Net sales by selected interval" tip="Revenue trend" />
                    <div className="chartcontrols">
                      <div className="chartlegend"><span className="legenddot" style={{ background: chartColors[0] }} /> Revenue</div>
                      <span className="chart-period-label">{grain === 'week' ? 'Weekly' : grain === 'quarter' ? 'Quarterly' : 'Monthly'}</span>
                    </div>
                    <div className="chart">
                      <ResponsiveContainer width="100%" height="100%">
                        <AreaChart data={data.trend}>
                          <defs><linearGradient id="overview-revenue-fill" x1="0" y1="0" x2="0" y2="1">
                            <stop offset="0%" stopColor={chartColors[0]} stopOpacity={0.3} />
                            <stop offset="95%" stopColor={chartColors[0]} stopOpacity={0} />
                          </linearGradient></defs>
                          <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="var(--chart-grid)" />
                          <XAxis dataKey="period" tick={{ fill: 'var(--muted)', fontSize: 10 }} axisLine={false} tickLine={false} />
                          <YAxis tickFormatter={formatNumber} tick={{ fill: 'var(--muted)', fontSize: 10 }} axisLine={false} tickLine={false} />
                          <Tooltip content={<ChartTooltip currency />} />
                          <Area type="monotone" dataKey="revenue" name="Revenue" stroke={chartColors[0]} strokeWidth={2.5} fill="url(#overview-revenue-fill)" />
                        </AreaChart>
                      </ResponsiveContainer>
                    </div>
                  </div>
                  <div className="panel">
                    <SectionHeading title="Revenue by city and state" subtitle="Filtered geographic contribution" tip="Region" icon={<Globe size={18} className="muted" />} />
                    <div className="chart chart-tall">
                      <ResponsiveContainer width="100%" height="100%">
                        <BarChart data={data.regions.slice(0, 10)} layout="vertical" margin={{ left: 8, right: 12 }}>
                          <CartesianGrid strokeDasharray="3 3" horizontal={false} stroke="var(--chart-grid)" />
                          <XAxis type="number" tickFormatter={formatNumber} tick={{ fill: 'var(--muted)', fontSize: 10 }} />
                          <YAxis type="category" dataKey="location" width={150} tick={{ fill: 'var(--muted)', fontSize: 9 }} />
                          <Tooltip content={<ChartTooltip currency />} />
                          <Bar dataKey="revenue" name="Revenue" radius={[0, 5, 5, 0]}>
                            {data.regions.slice(0, 10).map((item, index) => <Cell key={item.location} fill={chartColors[index % chartColors.length]} />)}
                          </Bar>
                        </BarChart>
                      </ResponsiveContainer>
                    </div>
                    {!data.regions.length && <p className="emptyrow">No regions match these filters.</p>}
                  </div>
                </section>
                <section className="grid2">
                  <div className="panel">
                    <SectionHeading title="Revenue by product family" subtitle="Description-derived categories where source data has none" tip="Category" />
                    <div className="chart chart-tall">
                      <ResponsiveContainer width="100%" height="100%">
                        <BarChart data={data.categories} layout="vertical" margin={{ left: 8, right: 12 }}>
                          <CartesianGrid strokeDasharray="3 3" horizontal={false} stroke="var(--chart-grid)" />
                          <XAxis type="number" tickFormatter={formatNumber} tick={{ fill: 'var(--muted)', fontSize: 10 }} />
                          <YAxis type="category" dataKey="category" width={145} tick={{ fill: 'var(--muted)', fontSize: 9 }} />
                          <Tooltip content={<ChartTooltip currency />} />
                          <Bar dataKey="revenue" name="Revenue" radius={[0, 5, 5, 0]}>
                            {data.categories.map((item, index) => <Cell key={item.category} fill={chartColors[index % chartColors.length]} />)}
                          </Bar>
                        </BarChart>
                      </ResponsiveContainer>
                    </div>
                  </div>
                  <div className="panel">
                    <SectionHeading title="Top products" subtitle="Highest net revenue in this view" tip="Product performance" />
                    <div className="chart chart-tall">
                      <ResponsiveContainer width="100%" height="100%">
                        <BarChart data={data.products.slice(0, 8)} layout="vertical" margin={{ left: 8, right: 12 }}>
                          <CartesianGrid strokeDasharray="3 3" horizontal={false} stroke="var(--chart-grid)" />
                          <XAxis type="number" tickFormatter={formatNumber} tick={{ fill: 'var(--muted)', fontSize: 10 }} />
                          <YAxis type="category" dataKey="product" width={155} tick={{ fill: 'var(--muted)', fontSize: 9 }} tickFormatter={value => value.length > 23 ? `${value.slice(0, 21)}…` : value} />
                          <Tooltip content={<ChartTooltip currency />} />
                          <Bar dataKey="revenue" name="Revenue" fill={chartColors[0]} radius={[0, 5, 5, 0]} />
                        </BarChart>
                      </ResponsiveContainer>
                    </div>
                  </div>
                </section>
                <section className="footnote">
                  <span><Activity size={14} /> {error ? 'Analytics connection issue' : 'Analytics engine operational'}</span>
                  <span><Database size={14} /> {data.overview.orders.toLocaleString()} orders analyzed</span>
                  <span><Cloud size={14} /> {mode === 'duckdb' ? `DuckDB · ${connectionInfo?.database || 'connection unavailable'}` : mode === 'demo' ? 'Local demo data' : mode === 'snowflake' ? 'Snowflake configured' : 'Uploaded dataset'}</span>
                </section>
              </>
            )}

            {activeSection === 'products' && (
              <>
                <section className="grid2">
                  <div className="panel">
                    <SectionHeading title="Product revenue" subtitle="Ranked products under the active filters" tip="Product performance" />
                    <div className="chart chart-tall">
                      <ResponsiveContainer width="100%" height="100%">
                        <BarChart data={data.products} layout="vertical" margin={{ left: 8, right: 16 }}>
                          <CartesianGrid strokeDasharray="3 3" horizontal={false} stroke="var(--chart-grid)" />
                          <XAxis type="number" tickFormatter={formatNumber} tick={{ fill: 'var(--muted)', fontSize: 10 }} />
                          <YAxis type="category" dataKey="product" width={180} tick={{ fill: 'var(--muted)', fontSize: 9 }} tickFormatter={value => value.length > 27 ? `${value.slice(0, 25)}…` : value} />
                          <Tooltip content={<ChartTooltip currency />} />
                          <Bar dataKey="revenue" name="Revenue" radius={[0, 5, 5, 0]}>
                            {data.products.map((item, index) => <Cell key={`${item.product}-${index}`} fill={chartColors[index % chartColors.length]} />)}
                          </Bar>
                        </BarChart>
                      </ResponsiveContainer>
                    </div>
                  </div>
                  <div className="panel">
                    <SectionHeading title="Product family comparison" subtitle="Revenue by inferred or supplied category" tip="Category" />
                    <div className="chart chart-tall">
                      <ResponsiveContainer width="100%" height="100%">
                        <BarChart data={data.categories} margin={{ left: 0, right: 10 }}>
                          <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="var(--chart-grid)" />
                          <XAxis dataKey="category" interval={0} angle={-18} textAnchor="end" height={55} tick={{ fill: 'var(--muted)', fontSize: 9 }} />
                          <YAxis tickFormatter={formatNumber} tick={{ fill: 'var(--muted)', fontSize: 10 }} />
                          <Tooltip content={<ChartTooltip currency />} />
                          <Bar dataKey="revenue" name="Revenue" radius={[5, 5, 0, 0]}>
                            {data.categories.map((item, index) => <Cell key={item.category} fill={chartColors[index % chartColors.length]} />)}
                          </Bar>
                        </BarChart>
                      </ResponsiveContainer>
                    </div>
                  </div>
                </section>
                <section className="panel">
                  <SectionHeading title="Product details" subtitle="Net units and revenue for the selected filters" tip="Product performance" icon={<Boxes size={18} className="muted" />} />
                  <div className="tablewrap">
                    <table><thead><tr><th>PRODUCT</th><th>CATEGORY</th><th>UNITS</th><th>ORDERS</th><th>REVENUE</th></tr></thead>
                      <tbody>
                        {data.products.map((product, index) => (
                          <tr key={`${product.product}-${index}`}>
                            <td><span className="productrank">{index + 1}</span>{product.product}</td>
                            <td><span className="pill">{product.category}</span></td>
                            <td>{product.units.toLocaleString()}</td><td>{product.orders.toLocaleString()}</td>
                            <td className="amount">{formatCurrency(product.revenue)}</td>
                          </tr>
                        ))}
                        {!data.products.length && <tr><td colSpan="5" className="emptyrow">No products match these filters.</td></tr>}
                      </tbody>
                    </table>
                  </div>
                </section>
              </>
            )}

            {activeSection === 'customers' && (
              <section className="grid2">
                <div className="panel">
                  <SectionHeading title="Customer segments" subtitle="RFM groups within the active filters" tip="Customer segments" icon={<Users size={18} className="muted" />} />
                  <div className="segmentbody">
                    <div className="donut">
                      <ResponsiveContainer width="100%" height="100%">
                        <PieChart>
                          <Pie data={data.segments} dataKey="customers" nameKey="segment" innerRadius={58} outerRadius={83} paddingAngle={3} stroke="none"
                            onMouseEnter={entry => setHoveredSegment(entry)} onMouseLeave={() => setHoveredSegment(null)}>
                            {data.segments.map((segment, index) => (
                              <Cell key={segment.segment} fill={chartColors[index % chartColors.length]} />
                            ))}
                          </Pie>
                        </PieChart>
                      </ResponsiveContainer>
                      <div className="donutcenter"><b>{formatNumber(data.overview.customers)}</b><small>Customers</small></div>
                    </div>
                    <div className="segmentlegend">
                      {data.segments.map((segment, index) => (
                        <button key={segment.segment} type="button" className={hoveredSegment?.segment === segment.segment ? 'selected' : ''}
                          onMouseEnter={() => setHoveredSegment(segment)} onMouseLeave={() => setHoveredSegment(null)}
                          onFocus={() => setHoveredSegment(segment)} onBlur={() => setHoveredSegment(null)}>
                          <span style={{ background: chartColors[index % chartColors.length] }} />
                          <label>{segment.segment}</label><b>{segment.customers.toLocaleString()}</b>
                        </button>
                      ))}
                      {!data.segments.length && <p className="emptyrow">No customer segments available for these filters.</p>}
                    </div>
                  </div>
                  <div className="segment-detail" role="status" aria-live="polite">
                    {hoveredSegment
                      ? <><b>{hoveredSegment.segment}</b><span>{hoveredSegment.customers.toLocaleString()} customers</span><strong>{formatCurrency(hoveredSegment.revenue)} net revenue</strong></>
                      : 'Hover or focus a segment to inspect its customers and revenue.'}
                  </div>
                </div>
                <div className="panel">
                  <SectionHeading title="Customer value" subtitle="Highest monetary value in the selected area and period" tip="High-value customers" icon={<Target size={18} className="muted" />} />
                  <div className="chart chart-tall">
                    <ResponsiveContainer width="100%" height="100%">
                      <BarChart data={data.rfm.slice(0, 8)} layout="vertical" margin={{ left: 6, right: 12 }}>
                        <CartesianGrid strokeDasharray="3 3" horizontal={false} stroke="var(--chart-grid)" />
                        <XAxis type="number" tickFormatter={formatNumber} tick={{ fill: 'var(--muted)', fontSize: 10 }} />
                        <YAxis type="category" dataKey="customer_id" width={65} tick={{ fill: 'var(--muted)', fontSize: 9 }} />
                        <Tooltip content={<ChartTooltip currency />} />
                        <Bar dataKey="monetary" name="Monetary value" fill={chartColors[0]} radius={[0, 5, 5, 0]} />
                      </BarChart>
                    </ResponsiveContainer>
                  </div>
                  <div className="tablewrap">
                    <table><thead><tr><th>CUSTOMER</th><th>SEGMENT</th><th>ORDERS</th><th>VALUE</th></tr></thead>
                      <tbody>
                        {data.rfm.slice(0, 7).map(customer => (
                          <tr key={customer.customer_id}><td className="amount">{customer.customer_id}</td>
                            <td><span className="pill">{customer.segment}</span></td><td>{customer.frequency}</td>
                            <td className="amount">{formatCurrency(customer.monetary)}</td></tr>
                        ))}
                        {!data.rfm.length && <tr><td colSpan="4" className="emptyrow">No customer records match these filters.</td></tr>}
                      </tbody>
                    </table>
                  </div>
                </div>
              </section>
            )}

            {activeSection === 'forecast' && (
              <section className="grid2">
                <div className="panel">
                  <SectionHeading title="Historical revenue trend" subtitle="Context for the forward estimate" tip="Revenue trend" />
                  <div className="chart chart-tall">
                    <ResponsiveContainer width="100%" height="100%">
                      <AreaChart data={data.trend}>
                        <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="var(--chart-grid)" />
                        <XAxis dataKey="period" tick={{ fill: 'var(--muted)', fontSize: 10 }} />
                        <YAxis tickFormatter={formatNumber} tick={{ fill: 'var(--muted)', fontSize: 10 }} />
                        <Tooltip content={<ChartTooltip currency />} />
                        <Area type="monotone" dataKey="revenue" name="Revenue" stroke={chartColors[0]} fill={chartColors[0]} fillOpacity={0.18} />
                      </AreaChart>
                    </ResponsiveContainer>
                  </div>
                </div>
                <div className="panel">
                  <SectionHeading title="Baseline revenue forecast" subtitle={`Linear Regression · next 6 ${grain === 'week' ? 'weeks' : grain === 'quarter' ? 'quarters' : 'months'}`} tip="Forecast" />
                  {data.forecast.length ? (
                    <>
                      <div className="chart chart-tall">
                        <ResponsiveContainer width="100%" height="100%">
                          <AreaChart data={data.forecast}>
                            <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="var(--chart-grid)" />
                            <XAxis dataKey="period" tick={{ fill: 'var(--muted)', fontSize: 10 }} />
                            <YAxis tickFormatter={formatNumber} tick={{ fill: 'var(--muted)', fontSize: 10 }} />
                            <Tooltip content={<ChartTooltip currency />} />
                            <Area type="monotone" dataKey="upper" name="Upper range" stroke={FORECAST_MODEL_COLORS.linear_regression} fill={FORECAST_MODEL_COLORS.linear_regression} fillOpacity={0.08} />
                            <Area type="monotone" dataKey="forecast" name="Linear Regression" stroke={FORECAST_MODEL_COLORS.linear_regression} fill={FORECAST_MODEL_COLORS.linear_regression} fillOpacity={0.28} />
                            <Area type="monotone" dataKey="lower" name="Lower range" stroke={FORECAST_MODEL_COLORS.linear_regression} fill={FORECAST_MODEL_COLORS.linear_regression} fillOpacity={0.05} />
                          </AreaChart>
                        </ResponsiveContainer>
                      </div>
                      <div className="forecastlist">
                        {data.forecast.map(item => <div key={item.period}><span>{item.period}</span><b>{formatCurrency(item.forecast)}</b>
                          <small>{formatCurrency(item.lower)} – {formatCurrency(item.upper)} <InfoTip term="Forecast range" /></small></div>)}
                      </div>
                    </>
                  ) : <p className="emptyrow">Not enough filtered history to calculate a forecast.</p>}
                  <div className="note">A linear-regression baseline for comparison. The selected period limits the history used as the forecast origin.</div>
                </div>
              </section>
            )}

            {activeSection === 'forecast' && (
              <section className="panel" aria-label="Forecast model comparison">
                <SectionHeading
                  title="Forecast model comparison"
                  subtitle="Monthly revenue · chronological holdout · regional features for XGBoost"
                  tip="Forecast"
                />
                {data.comparison?.best_model ? (
                  <div className="insight" role="status">
                    <BrainCircuit size={15} />
                    <span>
                      Best holdout model: <b>{bestForecastModel}</b> by lowest RMSE.
                      Evaluation uses the final {data.comparison.holdout.months} months
                      ({data.comparison.holdout.from} to {data.comparison.holdout.to}).
                    </span>
                  </div>
                ) : (
                  <p className="emptyrow">At least 18 monthly periods are required to compare seasonal forecasts.</p>
                )}
                <div className="chartlegend model-legend" aria-label="Forecast model colors">
                  {[
                    ['linear_regression', 'Linear Regression'],
                    ['prophet', 'Prophet'],
                    ['xgboost', 'XGBoost'],
                  ].map(([key, label]) => (
                    <span key={key}><i className="model-swatch" style={{ background: FORECAST_MODEL_COLORS[key] }} />{label}</span>
                  ))}
                </div>
                <div className="chart chart-tall">
                  {data.comparison?.forecast?.length ? (
                    <ResponsiveContainer width="100%" height="100%">
                      <LineChart data={data.comparison.forecast}>
                        <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="var(--chart-grid)" />
                        <XAxis dataKey="period" tick={{ fill: 'var(--muted)', fontSize: 10 }} />
                        <YAxis tickFormatter={formatNumber} tick={{ fill: 'var(--muted)', fontSize: 10 }} />
                        <Tooltip content={<ChartTooltip currency />} />
                        <Line type="monotone" dataKey="linear_regression" name="Linear Regression" stroke={FORECAST_MODEL_COLORS.linear_regression} strokeWidth={2} dot={false} />
                        <Line type="monotone" dataKey="prophet" name="Prophet" stroke={FORECAST_MODEL_COLORS.prophet} strokeWidth={2} dot={false} />
                        <Line type="monotone" dataKey="xgboost" name="XGBoost" stroke={FORECAST_MODEL_COLORS.xgboost} strokeWidth={2} dot={false} />
                      </LineChart>
                    </ResponsiveContainer>
                  ) : null}
                </div>
                {data.comparison?.best_model && (
                  <section className="grid2 forecast-metric-charts" aria-label="Forecast accuracy metric charts">
                    <div className="panel">
                      <SectionHeading title="Absolute holdout error" subtitle="MAE and RMSE in GBP · lower is better" tip="Forecast" />
                      <div className="chart">
                        <ResponsiveContainer width="100%" height="100%">
                          <BarChart data={absoluteErrorMetrics}>
                            <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="var(--chart-grid)" />
                            <XAxis dataKey="metric" tick={{ fill: 'var(--muted)', fontSize: 10 }} />
                            <YAxis tickFormatter={formatNumber} tick={{ fill: 'var(--muted)', fontSize: 10 }} />
                            <Tooltip content={<ChartTooltip currency />} />
                            <Bar dataKey="linear_regression" name="Linear Regression" fill={FORECAST_MODEL_COLORS.linear_regression} />
                            <Bar dataKey="prophet" name="Prophet" fill={FORECAST_MODEL_COLORS.prophet} />
                            <Bar dataKey="xgboost" name="XGBoost" fill={FORECAST_MODEL_COLORS.xgboost} />
                          </BarChart>
                        </ResponsiveContainer>
                      </div>
                    </div>
                    <div className="panel">
                      <SectionHeading title="Relative holdout error" subtitle="WAPE and sMAPE · percent · lower is better" tip="Forecast" />
                      <div className="chart">
                        <ResponsiveContainer width="100%" height="100%">
                          <BarChart data={relativeErrorMetrics}>
                            <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="var(--chart-grid)" />
                            <XAxis dataKey="metric" tick={{ fill: 'var(--muted)', fontSize: 10 }} />
                            <YAxis tickFormatter={value => `${formatNumber(value)}%`} tick={{ fill: 'var(--muted)', fontSize: 10 }} />
                            <Tooltip content={<ChartTooltip valueType="percent" />} />
                            <Bar dataKey="linear_regression" name="Linear Regression" fill={FORECAST_MODEL_COLORS.linear_regression} />
                            <Bar dataKey="prophet" name="Prophet" fill={FORECAST_MODEL_COLORS.prophet} />
                            <Bar dataKey="xgboost" name="XGBoost" fill={FORECAST_MODEL_COLORS.xgboost} />
                          </BarChart>
                        </ResponsiveContainer>
                      </div>
                    </div>
                    <div className="panel">
                      <SectionHeading title="Seasonal-naive comparison" subtitle="MASE below 1 beats the seasonal-naive baseline" tip="Forecast" />
                      <div className="chart">
                        <ResponsiveContainer width="100%" height="100%">
                          <BarChart data={comparisonEvaluation}>
                            <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="var(--chart-grid)" />
                            <XAxis dataKey="model" tick={{ fill: 'var(--muted)', fontSize: 9 }} />
                            <YAxis tickFormatter={formatNumber} tick={{ fill: 'var(--muted)', fontSize: 10 }} />
                            <ReferenceLine y={1} stroke="var(--muted)" strokeDasharray="4 4" />
                            <Tooltip content={<ChartTooltip />} />
                            <Bar dataKey="mase" name="MASE" radius={[5, 5, 0, 0]}>
                              {comparisonEvaluation.map(model => (
                                <Cell key={model.key} fill={FORECAST_MODEL_COLORS[model.key]} />
                              ))}
                            </Bar>
                          </BarChart>
                        </ResponsiveContainer>
                      </div>
                    </div>
                  </section>
                )}
                <div className="tablewrap">
                  <table>
                    <thead><tr><th>MODEL</th><th>MAE</th><th>RMSE</th><th>MAPE</th><th>sMAPE</th><th>WAPE</th><th>MASE</th><th>BIAS</th><th>HOLDOUT</th></tr></thead>
                    <tbody>
                      {data.comparison?.evaluation?.map(model => (
                        <tr key={model.key}>
                          <td><i className="model-swatch" style={{ background: FORECAST_MODEL_COLORS[model.key] }} />{model.model} {model.key === data.comparison.best_model && <span className="forecasttag">BEST</span>}</td>
                          <td>{model.mae == null ? '—' : formatCurrency(model.mae)}</td>
                          <td>{model.rmse == null ? '—' : formatCurrency(model.rmse)}</td>
                          <td>{model.mape == null ? '—' : `${Number(model.mape).toFixed(2)}%`}</td>
                          <td>{model.smape == null ? '—' : `${Number(model.smape).toFixed(2)}%`}</td>
                          <td>{model.wape == null ? '—' : `${Number(model.wape).toFixed(2)}%`}</td>
                          <td>{model.mase == null ? '—' : `${Number(model.mase).toFixed(3)}×`}</td>
                          <td>{model.bias == null ? '—' : formatCurrency(model.bias)}</td>
                          <td>{model.status === 'ready' ? `${data.comparison.holdout.months} months` : model.reason}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
                <div className="note">
                  MAE/RMSE are currency errors; MAPE excludes zero-revenue months; sMAPE and WAPE are percentage errors; MASE is scaled against a 12-month seasonal-naive forecast (or lag-1 when history is shorter); positive bias means over-forecasting.
                  XGBoost uses prior-month, three/six-month lags, three/six-month rolling averages, month, quarter, and state/country features. Holdout metrics are not guarantees of future accuracy.
                </div>
              </section>
            )}

            {activeSection === 'data' && (
              <section className="panel dataimport">
                <div className="importicon"><Upload size={20} /></div>
                <div className="importcopy">
                  <h2>Data management <InfoTip term="Data management" /></h2>
                  <p>The active dataset is <b>{data.filters?.dataset_name || (mode === 'uci_dataset' ? 'UCI Online Retail II' : 'Uploaded sales dataset')}</b>. Upload one or more related CSV/XLSX files, or a ZIP archive, to replace the Local dataset; upload switches the dashboard to Local. Olist order, item, product, customer and category tables are joined automatically. Missing product categories are inferred; supplied category columns are retained.</p>
                  {dataSource === 'duckdb' && connectionInfo?.connected && datasetInfo && (
                    <small role="status">
                      Connected to {connectionInfo.database} · {Number(datasetInfo.loaded_rows || 0).toLocaleString()} rows · {Number(datasetInfo.customers || 0).toLocaleString()} customers · {Number(datasetInfo.products || 0).toLocaleString()} products · {datasetInfo.date_min} to {datasetInfo.date_max}
                    </small>
                  )}
                  {uploadMessage && <small className={`uploadmsg ${uploadMessage.type}`} role="status">{uploadMessage.text}</small>}
                </div>
                <label className={`uploadbtn ${uploading ? 'disabled' : ''}`}>
                  <Upload size={15} /> {uploading ? 'Analyzing files…' : 'Upload sales files'}
                  <input type="file" accept=".csv,.xlsx,.xls,.zip" multiple onChange={handleUpload} disabled={uploading} hidden />
                </label>
              </section>
            )}

            {activeSection === 'insights' && (
              <>
                <section className="insight-grid">
                  <InsightCard icon={<Globe />} label="LEADING CITY / STATE" title={topRegion?.location || topRegion?.region || 'No region data'} value={topRegion ? formatCurrency(topRegion.revenue) : '—'} detail={topRegion ? `${topRegion.orders.toLocaleString()} orders · ${topRegion.customers.toLocaleString()} customers` : 'No matching sales'} />
                  <InsightCard icon={<Boxes />} label="TOP PRODUCT" title={topProduct?.product || 'No product data'} value={topProduct ? formatCurrency(topProduct.revenue) : '—'} detail={topProduct?.category || 'No matching sales'} />
                  <InsightCard icon={<ShoppingBag />} label="TOP PRODUCT FAMILY" title={topCategory?.category || 'No category data'} value={topCategory ? formatCurrency(topCategory.revenue) : '—'} detail={topCategory ? `${topCategory.products.toLocaleString()} products · ${topCategory.units.toLocaleString()} units` : 'No matching sales'} />
                  <InsightCard icon={<Users />} label="LEADING CUSTOMER SEGMENT" title={topSegment?.segment || 'No segment data'} value={topSegment ? formatCurrency(topSegment.revenue) : '—'} detail={topSegment ? `${topSegment.customers.toLocaleString()} customers` : 'No matching sales'} />
                </section>
                <section className="grid2">
                  <div className="panel">
                    <SectionHeading title="Orders over time" subtitle="Order count under the active filters" tip="Orders" />
                    <div className="chart chart-tall">
                      <ResponsiveContainer width="100%" height="100%">
                        <BarChart data={data.trend}>
                          <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="var(--chart-grid)" />
                          <XAxis dataKey="period" tick={{ fill: 'var(--muted)', fontSize: 9 }} />
                          <YAxis tickFormatter={formatNumber} tick={{ fill: 'var(--muted)', fontSize: 10 }} />
                          <Tooltip content={<ChartTooltip />} />
                          <Bar dataKey="orders" name="Orders" fill={chartColors[0]} radius={[5, 5, 0, 0]} />
                        </BarChart>
                      </ResponsiveContainer>
                    </div>
                  </div>
                  <div className="panel">
                    <SectionHeading title="Returns and net sales" subtitle="Sales values in GBP" tip="Revenue" />
                    <div className="insight-metrics">
                      <div><span>Net revenue</span><strong>{formatCurrency(data.overview.revenue)}</strong></div>
                      <div><span>Returns value</span><strong>{formatCurrency(data.overview.returns_value)}</strong></div>
                      <div><span>Net units sold</span><strong>{formatNumber(data.overview.units_sold)}</strong></div>
                      <div><span>Average order value</span><strong>{formatCurrency(data.overview.average_order_value)}</strong></div>
                    </div>
                  </div>
                </section>
              </>
            )}

            {activeSection === 'settings' && (
              <section className="panel settings-panel">
                <SectionHeading title="Dashboard settings" subtitle="Personalize how this dashboard looks" tip="Color theme" icon={<Settings size={18} className="muted" />} />
                <div className="settings-grid">
                  <label className="setting-field"><span>Color theme <InfoTip term="Color theme" /></span>
                    <span className="setting-select-wrap"><select value={theme} onChange={event => setTheme(event.target.value)}>
                      <option value="dark">Dark</option><option value="light">Light</option>
                    </select>{theme === 'dark' ? <Moon size={15} /> : <Sun size={15} />}</span>
                  </label>
                  <div className="setting-field accent-setting"><span>Accent colors <InfoTip term="Accent colors" /></span>
                    <div className="accent-options" role="group" aria-label="Accent color palette">
                      {Object.entries(ACCENTS).map(([key, palette]) => (
                        <button key={key} type="button" className={`accent-choice ${accent === key ? 'selected' : ''}`}
                          style={{ '--swatch': palette.colors[0] }} onClick={() => setAccent(key)}
                          aria-label={palette.label} aria-pressed={accent === key} title={palette.label}>
                          {accent === key && <Check size={14} />}
                        </button>
                      ))}
                    </div>
                  </div>
                  <label className="setting-field"><span>Layout density <InfoTip term="Layout density" /></span>
                    <select value={density} onChange={event => setDensity(event.target.value)}>
                      <option value="comfortable">Comfortable</option><option value="compact">Compact</option>
                    </select>
                  </label>
                  <button type="button" className="clear reset-settings" onClick={resetSettings}>Reset appearance</button>
                </div>
              </section>
            )}
          </section>
        )}
      </main>
    </div>
  );
}

async function fetchJson(path, options = {}) {
  const response = await fetch(`${API}${path}`, options);
  const body = await response.text();
  let result = null;
  if (body) {
    try {
      result = JSON.parse(body);
    } catch {
      const message = body.trim().slice(0, 200) || response.statusText;
      throw new Error(response.ok
        ? `API returned an invalid response: ${message}`
        : `API request failed (${response.status}): ${message}`);
    }
  }
  if (!response.ok) throw new Error((result && result.detail) || `API request failed (${response.status}).`);
  return result;
}

function Kpi({ icon, label, term, value, note, positive }) {
  return (
    <div className="kpi">
      <div className="kpileft">
        <div className="kpiicon">{icon}</div>
        <span>{label} <InfoTip term={term} /></span>
      </div>
      <strong>{value ?? '—'}</strong>
      <small>
        {positive === undefined ? null : positive ? <ArrowUpRight size={14} /> : <ArrowDownRight size={14} />}
        {note}
      </small>
    </div>
  );
}

function InsightCard({ icon, label, title, value, detail }) {
  return (
    <article className="insight-card">
      <div className="insight-card-icon">{icon}</div>
      <span>{label}</span>
      <h2>{title}</h2>
      <strong>{value}</strong>
      <small>{detail}</small>
    </article>
  );
}

createRoot(document.getElementById('root')).render(<App />);

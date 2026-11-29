import React, { useState } from 'react';
import { ArrowRight, Check, CloudRain, Compass, RefreshCw, ShieldCheck, Siren, Sparkles, Send, X } from 'lucide-react';
import { useLanguage } from '../i18n.jsx';
import OperationsCalendar from './OperationsCalendar';
import PredictChat from './PredictChat';
import RespondSmsPanel from './RespondSmsPanel';

const agents = {
  predict: {
    icon: CloudRain,
    title: ['Predict', 'मौसम अनुमान', 'వాతావరణ అంచనా'],
    goal: ['Compare live forecasts with historical rainfall and recorded area impacts.', 'लाइव पूर्वानुमान की तुलना हाल की बारिश और दर्ज क्षेत्रीय प्रभावों से करें।', 'ప్రత్యక్ష అంచనాలను ఇటీవలి వర్షపాతం, నమోదైన ప్రాంతీయ ప్రభావాలతో పోల్చండి.'],
    data: ['Live weather, recent rainfall, logged impacts, and the trained rainfall, heavy-rain, heat-stress, and cyclone model outputs.', 'लाइव मौसम, हाल की वर्षा, दर्ज प्रभाव, और प्रशिक्षित वर्षा, भारी वर्षा, ताप-तनाव व चक्रवात मॉडल के परिणाम।', 'ప్రత్యక్ష వాతావరణం, ఇటీవలి వర్షపాతం, నమోదైన ప్రభావాలు, మరియు శిక్షణ పొందిన వర్షం, భారీ వర్షం, వేడి ఒత్తిడి, తుఫాను నమూనా ఫలితాలు.'],
    output: ['Rain-event comparison, focus areas, data gaps and officer verification checks.', 'बारिश की तुलना, ध्यान देने योग्य क्षेत्र, डेटा की कमी और अधिकारी जाँच।', 'వర్షపాతం పోలిక, దృష్టి ప్రాంతాలు, డేటా లోపాలు, అధికారి తనిఖీలు.'],
    placeholder: 'e.g. Last year flood in Hyderabad or Musi river overflow...'
  },
  prepare: {
    icon: Compass,
    title: ['Prepare', 'तैयारी', 'సన్నద్ధత'],
    goal: ['Turn forecasts, past impacts and available resources into pre-event readiness checks.', 'पूर्वानुमान, पिछले प्रभावों और उपलब्ध संसाधनों से आपदा-पूर्व तैयारी जाँचें बनाएँ।', 'అంచనా, గత ప్రభావాలు, అందుబాటులోని వనరులతో విపత్తుకు ముందస్తు తనిఖీలు రూపొందించండి.'],
    data: ['Current zone risks, recent rain impacts and aggregated available-unit types and positioning.', 'मौजूदा क्षेत्रीय जोखिम, हाल के वर्षा प्रभाव और उपलब्ध दलों का सार।', 'ప్రస్తుత ప్రాంతీయ ప్రమాదాలు, ఇటీవలి వర్ష ప్రభావాలు, అందుబాటులోని బృందాల సమగ్ర వివరాలు.'],
    output: ['Evidence-linked readiness actions, resource gaps and officer checks. No assignments.', 'सबूत-आधारित तैयारी कार्य, संसाधन की कमी और अधिकारी जाँच। तैनाती नहीं।', 'ఆధారాలతో కూడిన సన్నద్ధత చర్యలు, వనరుల లోపాలు, అధికారి తనిఖీలు. కేటాయింపులు లేవు.'],
    placeholder: 'e.g. Check boat readiness for Musi river zones...'
  },
  respond: {
    icon: Siren,
    title: ['Respond', 'प्रतिक्रिया', 'ప్రతిస్పందన'],
    goal: ['Assess active reported incidents and help the officer coordinate a safe response.', 'सक्रिय दर्ज घटनाओं का आकलन कर अधिकारी को सुरक्षित प्रतिक्रिया समन्वय में सहायता दें।', 'ప్రస్తుతం నమోదైన ఘటనలను అంచనా వేసి, సురక్షిత ప్రతిస్పందన సమన్వయంలో అధికారికి సహాయపడండి.'],
    data: ['Active incident counts by type, reported urgency and zone; logged road closures; live risk; available resource counts.', 'प्रकार, तात्कालिकता और क्षेत्र के अनुसार सक्रिय घटनाएँ; दर्ज सड़क बंद; लाइव जोखिम; उपलब्ध संसाधनों की संख्या।', 'రకం, అత్యవసరత, ప్రాంతం వారీగా ఘటనలు; నమోదైన రోడ్డు మూసివేతలు; ప్రత్యక్ష ప్రమాదం; వనరుల సంఖ్య.'],
    output: ['Priority areas, suggested coordination steps and what an officer must verify. No dispatch.', 'प्राथमिकता वाले क्षेत्र, समन्वय सुझाव और अधिकारी द्वारा जाँची जाने वाली बातें। रवाना नहीं करता।', 'ప్రాధాన్యత ప్రాంతాలు, సమన్వయ సూచనలు, అధికారి నిర్ధారించాల్సిన అంశాలు. పంపిణీ చేయదు.'],
    placeholder: 'e.g. Focus on trapped citizens near Nampally underpass...'
  },
};

const SUGGESTION_CHIPS = [
  "2025 August heavy rainfall",
  "Moosarambagh bridge overflow",
  "Nampally metro waterlogging",
  "Banjara Hills rain impacts"
];

const AGENT_IDS = ['predict', 'prepare', 'respond'];
const NEXT_AFTER = { predict: 'prepare', prepare: 'respond', respond: 'complete' };
const GATE_COPY = {
  prepare: {
    title: 'Predict ready — officer approval required',
    action: 'Approve Predict → run Prepare',
  },
  respond: {
    title: 'Prepare ready — officer approval required',
    action: 'Approve Prepare → run Respond',
  },
  complete: {
    title: 'Respond ready — officer approval required',
    action: 'Approve Respond → end sequence',
  },
};
const MODEL_FORECAST_ORDER = ['rainfall', 'heavy_rain', 'heatwave', 'cyclone'];

function istDateString(offsetDays = 0) {
  const shifted = new Date(Date.now() + 5.5 * 3600000 + offsetDays * 86400000);
  const year = shifted.getUTCFullYear();
  const month = String(shifted.getUTCMonth() + 1).padStart(2, '0');
  const day = String(shifted.getUTCDate()).padStart(2, '0');
  return `${year}-${month}-${day}`;
}

function zoneLatLng(zone) {
  const polygon = zone?.polygon;
  if (polygon?.type === 'Point' && Array.isArray(polygon.coordinates) && polygon.coordinates.length >= 2) {
    const lng = Number(polygon.coordinates[0]);
    const lat = Number(polygon.coordinates[1]);
    if (Number.isFinite(lat) && Number.isFinite(lng)) return { lat, lng };
  }
  if (zone?.lat != null && zone?.lng != null) {
    const lat = Number(zone.lat);
    const lng = Number(zone.lng);
    if (Number.isFinite(lat) && Number.isFinite(lng)) return { lat, lng };
  }
  return null;
}

function ModelForecastPanel({ forecasts }) {
  if (!forecasts) return null;
  const cards = MODEL_FORECAST_ORDER.map((id) => forecasts[id]).filter(Boolean);
  if (!cards.length) return null;
  return (
    <div className="flex flex-col gap-2">
      <div className="text-[12px] uppercase font-medium text-[#64748B] tracking-wider">
        Model forecast
      </div>
      <div className="flex flex-col divide-y divide-[#E2E8F0] border-t border-b border-[#E2E8F0]">
        {cards.map((card) => {
          const metrics = card.test_metrics && typeof card.test_metrics === 'object'
            ? Object.entries(card.test_metrics).filter(([, value]) => value !== null && value !== undefined)
            : [];
          return (
            <div key={card.id} className="py-2.5 flex flex-col gap-1">
              <div className="flex items-center justify-between gap-3">
                <span className="font-medium text-[#0F172A] text-[14px]">{card.name}</span>
                <span className="text-[12px] uppercase text-[#64748B]">
                  {card.available ? (card.confidence || card.method || 'reported') : 'unavailable'}
                </span>
              </div>
              <p className="text-[14px] text-[#475569]">
                {card.available ? card.headline : `Unavailable. ${card.unavailable_reason || 'Model output is unavailable.'}`}
              </p>
              {card.mode === 'replay' && (
                <div className="text-[12px] text-[#09090B]">Historical replay · read-only</div>
              )}
              {card.location_scope && (
                <div className="text-[12px] text-[#64748B]">Location: {card.location_scope}{card.location?.distance_km != null ? ` · ${card.location.distance_km} km from the training cell` : ''}</div>
              )}
              {card.feature_through && (
                <div className="text-[12px] text-[#64748B]">Features through {card.feature_through}</div>
              )}
              {card.values?.actual_rain_mm != null && (
                <div className="text-[12px] text-[#09090B]">Archive actual: {card.values.actual_rain_mm} mm{card.values.actual_heavy == null ? '' : card.values.actual_heavy ? ' · heavy day' : ' · below 15.6 mm'}</div>
              )}
              {card.values?.actual_tmax_c != null && (
                <div className="text-[12px] text-[#09090B]">Archive actual max: {card.values.actual_tmax_c} °C</div>
              )}
              {card.for_date && (
                <div className="text-[12px] text-[#64748B]">Target: {card.for_date}</div>
              )}
              {card.available && card.alert !== null && card.alert !== undefined && (
                <div className="text-[12px] text-[#09090B]">
                  Alert {card.alert ? 'crossed' : 'not crossed'}
                  {card.threshold !== null && card.threshold !== undefined ? ` · threshold ${card.threshold}` : ''}
                </div>
              )}
              {metrics.length > 0 && (
                <div className="text-[12px] text-[#64748B]">
                  {metrics.map(([key, value]) => `${key} ${value}`).join(' · ')}
                </div>
              )}
              {card.limitation && (
                <p className="text-[12px] text-[#64748B]">{card.limitation}</p>
              )}
            </div>
          );
        })}
      </div>
    </div>
  );
}

function agentCardStatus(id, loadingAgents, results, errors, sequenceGate) {
  if (loadingAgents?.[id]) return 'running';
  if (errors?.[id]) return 'error';
  if (sequenceGate === id) return 'queued';
  if (sequenceGate === 'complete' && id === 'respond') return 'needs_approval';
  if (sequenceGate === 'prepare' && id === 'predict') return 'needs_approval';
  if (sequenceGate === 'respond' && id === 'prepare') return 'needs_approval';
  if (results?.[id]) return 'done';
  return 'idle';
}

export default function AgentPanel({
  status,
  results = {},
  errors = {},
  loadingAgents = {},
  onRun,
  onReviewPreparation,
  onShowEvacuationRoute,
  riskZones,
  operationsPlan,
}) {
  const { language } = useLanguage();
  const langIndex = language === 'hi' ? 1 : language === 'te' ? 2 : 0;
  const [selected, setSelected] = useState('predict');
  const [historyQuery, setHistoryQuery] = useState('');
  const [areaQuery, setAreaQuery] = useState('');
  const [sequenceActive, setSequenceActive] = useState(false);
  const [sequenceGate, setSequenceGate] = useState(null);
  const [sequenceBusy, setSequenceBusy] = useState(false);
  const [predictSnapshot, setPredictSnapshot] = useState(null);
  const [prepareSnapshot, setPrepareSnapshot] = useState(null);
  const [replayDate, setReplayDate] = useState('');
  const [locationChoice, setLocationChoice] = useState('training-cell');

  const selectedResult = results[selected];
  const current = agents[selected];
  const anyRunning = AGENT_IDS.some((id) => loadingAgents?.[id]) || sequenceBusy;
  const zoneName = (id) => riskZones?.find(zone => zone.id === id)?.name || Object.values(results).flatMap(result => result?.analysis_areas || []).find(area => area.zone_id === id)?.zone_name || id;

  const handleChipClick = (chipText) => {
    setHistoryQuery(chipText);
  };

  const locationOptions = [{ id: 'training-cell', label: 'Training cell (17.385°N, 78.487°E)' }];
  (riskZones || []).forEach((zone) => {
    const point = zoneLatLng(zone);
    if (!point) return;
    locationOptions.push({ id: zone.id, label: zone.name || zone.id, ...point });
  });

  const buildInputs = () => {
    const inputs = {};
    if (historyQuery.trim()) inputs.officer_query = historyQuery.trim();
    if (areaQuery.trim()) inputs.area_query = areaQuery.trim();
    if (replayDate) inputs.replay_date = replayDate;
    const chosen = locationOptions.find((item) => item.id === locationChoice);
    if (chosen?.lat != null && chosen?.lng != null) {
      inputs.lat = chosen.lat;
      inputs.lng = chosen.lng;
    }
    return inputs;
  };

  const resetSequence = () => {
    setSequenceActive(false);
    setSequenceGate(null);
    setSequenceBusy(false);
    setPredictSnapshot(null);
    setPrepareSnapshot(null);
  };

  const handleTriggerRun = (agentId = selected) => {
    if (sequenceActive) return;
    const configured = agentId === 'predict' ? status?.groq_configured : status?.configured;
    if (!configured) return;
    onRun(agentId, true, language, buildInputs());
  };

  const handleStartSequence = async () => {
    if (!canStartSequence || !onRun) return;
    setSequenceActive(true);
    setSequenceGate(null);
    setPredictSnapshot(null);
    setPrepareSnapshot(null);
    setSelected('predict');
    setSequenceBusy(true);
    try {
      const result = await onRun('predict', true, language, buildInputs());
      if (!result) {
        resetSequence();
        return;
      }
      setPredictSnapshot(result);
      setSequenceGate('prepare');
    } catch {
      resetSequence();
    } finally {
      setSequenceBusy(false);
    }
  };

  const handleApproveGate = async () => {
    if (!sequenceGate || sequenceBusy || !onRun) return;
    if (sequenceGate === 'complete') {
      resetSequence();
      return;
    }

    const nextAgent = sequenceGate;
    setSequenceBusy(true);
    setSequenceGate(null);
    setSelected(nextAgent);
    try {
      const inputs = { ...buildInputs() };
      if (nextAgent === 'prepare') {
        inputs.previous_agent_output = predictSnapshot?.predict ?? null;
      } else if (nextAgent === 'respond') {
        inputs.previous_agent_output = {
          predict: predictSnapshot?.predict ?? results.predict?.predict ?? null,
          prepare: prepareSnapshot?.prepare ?? results.prepare?.prepare ?? null,
        };
      }
      const result = await onRun(nextAgent, true, language, inputs);
      if (!result) {
        resetSequence();
        return;
      }
      if (nextAgent === 'prepare') setPrepareSnapshot(result);
      setSequenceGate(NEXT_AFTER[nextAgent]);
    } catch {
      resetSequence();
    } finally {
      setSequenceBusy(false);
    }
  };

  const assessmentLabels = {
    en: { title: 'Qualitative assessment', insufficient_data: 'Insufficient data', low: 'Low', moderate: 'Moderate', high: 'High', severe: 'Severe' },
    hi: { title: 'गुणात्मक आकलन', insufficient_data: 'अपर्याप्त डेटा', low: 'कम', moderate: 'मध्यम', high: 'उच्च', severe: 'गंभीर' },
    te: { title: 'గుణాత్మక అంచనా', insufficient_data: 'సరిపడా డేటా లేదు', low: 'తక్కువ', moderate: 'మధ్యస్థం', high: 'ఎక్కువ', severe: 'తీవ్రం' },
  }[language] || {};

  const levelBadge = (lvl) => {
    switch (lvl) {
      case 'severe': return { bg: '#FEE2E2', text: '#DC2626' };
      case 'high': return { bg: '#FEE2E2', text: '#DC2626' };
      case 'moderate': return { bg: '#FEF3C7', text: '#D97706' };
      case 'low': return { bg: '#DCFCE7', text: '#16A34A' };
      default: return { bg: '#F1F5F9', text: '#64748B' };
    }
  };

  const canStartSequence = Boolean(
    historyQuery.trim() &&
    status?.groq_configured &&
    status?.configured &&
    !anyRunning &&
    !sequenceActive
  );

  const getStartDisabledReason = () => {
    if (sequenceActive) return sequenceGate ? 'Waiting for officer approval before the next agent.' : 'Sequence in progress…';
    if (!historyQuery.trim()) return 'Enter an incident instruction';
    if (!status?.groq_configured || !status?.configured) return 'AI models not fully configured.';
    return '';
  };

  const statusLabel = (state) => {
    if (state === 'running') return 'Running…';
    if (state === 'needs_approval') return 'Needs approval';
    if (state === 'queued') return 'Queued';
    if (state === 'done') return 'Done';
    if (state === 'error') return 'Error';
    return 'Idle';
  };

  const gateCopy = sequenceGate ? GATE_COPY[sequenceGate] : null;

  return (
    <div className="flex flex-col gap-8 text-[14px]">
      {/* ── ONE PRIMARY SURFACE: Incident Command Form ── */}
      <section className="bg-white border border-[#E2E8F0] rounded-[6px] p-6 flex flex-col gap-6">
        <div>
          <h2 className="text-[16px] font-semibold text-[#0F172A] tracking-tight">
            Incident Command Form
          </h2>
          <p className="text-[14px] text-[#475569] mt-1">
            Run Predict, Prepare, and Respond in order. Each agent waits for officer approval before the next one starts.
          </p>
        </div>

        <div className="w-full flex flex-col gap-1.5">
          <label className="text-[12px] font-medium text-[#475569]">
            Incident instruction
          </label>
          <input
            type="text"
            value={historyQuery}
            onChange={(e) => setHistoryQuery(e.target.value)}
            placeholder="e.g. Retrieve recent rain effects and prepare for expected flooding near Musi river"
            className="vp-input"
            disabled={sequenceActive}
          />
          <div className="mt-1 flex flex-wrap items-center gap-2">
            {SUGGESTION_CHIPS.map(chip => <button key={chip} type="button" onClick={() => handleChipClick(chip)} disabled={sequenceActive} className="h-7 rounded-[6px] border border-[#E2E8F0] bg-white px-2.5 text-[12px] text-[#475569] hover:bg-[#F8FAFC] disabled:opacity-50">{chip}</button>)}
          </div>
        </div>

        <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
          <label className="flex flex-col gap-1.5 text-[12px] font-medium text-[#475569]">
            Model location
            <select
              value={locationChoice}
              onChange={(event) => setLocationChoice(event.target.value)}
              className="vp-input"
              disabled={sequenceActive}
            >
              {locationOptions.map((item) => (
                <option key={item.id} value={item.id}>{item.label}</option>
              ))}
            </select>
          </label>
          <label className="flex flex-col gap-1.5 text-[12px] font-medium text-[#475569]">
            Replay date
            <input
              type="date"
              value={replayDate}
              max={istDateString(-1)}
              onChange={(event) => setReplayDate(event.target.value)}
              className="vp-input"
              disabled={sequenceActive}
            />
          </label>
        </div>
        <p className="text-[12px] text-[#64748B]">
          Leave the date empty for the live forecast. A date replays that past day from the Open-Meteo archive, using only earlier days as features, and does not write to live operations. Points more than 40 km from the training cell are not scored.
        </p>

        <div className="flex flex-wrap items-center justify-between gap-4 pt-4 border-t border-[#E2E8F0]">
          <div className="text-[12px] text-[#64748B]">
            {!canStartSequence && getStartDisabledReason()}
          </div>

          <button
            onClick={handleStartSequence}
            disabled={!canStartSequence}
            className="vp-btn vp-btn-primary"
          >
            {sequenceBusy && !sequenceGate ? (
              <RefreshCw className="w-4 h-4 animate-spin" strokeWidth={1.5} />
            ) : (
              <Sparkles className="w-4 h-4" strokeWidth={1.5} />
            )}
            <span>
              {sequenceBusy && !sequenceGate ? 'Running Predict…' : 'Start with Predict'}
            </span>
          </button>
        </div>

        {gateCopy && (
          <div className="flex flex-col gap-3 rounded-[6px] border border-[#E2E8F0] bg-[#F8FAFC] p-4">
            <div className="flex items-start gap-2">
              <ShieldCheck className="mt-0.5 h-4 w-4 shrink-0 text-[#09090B]" strokeWidth={1.5} />
              <div>
                <p className="text-[14px] font-medium text-[#0F172A]">{gateCopy.title}</p>
                <p className="mt-1 text-[12px] text-[#64748B]">
                  Review the agent report below. Nothing advances until you approve. Reject stops the sequence.
                </p>
              </div>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <button
                type="button"
                onClick={handleApproveGate}
                disabled={sequenceBusy}
                className="vp-btn vp-btn-primary"
              >
                {sequenceBusy ? (
                  <RefreshCw className="w-4 h-4 animate-spin" strokeWidth={1.5} />
                ) : (
                  <Check className="w-4 h-4" strokeWidth={1.5} />
                )}
                <span>{gateCopy.action}</span>
              </button>
              <button
                type="button"
                onClick={resetSequence}
                disabled={sequenceBusy}
                className="vp-btn vp-btn-secondary"
              >
                <X className="w-4 h-4" strokeWidth={1.5} />
                <span>Reject / stop sequence</span>
              </button>
            </div>
          </div>
        )}
      </section>

      {/* ── THREE AGENT CARDS ── */}
      <section className="grid grid-cols-1 md:grid-cols-3 gap-4">
        {AGENT_IDS.map((id) => {
          const item = agents[id];
          const Icon = item.icon;
          const state = agentCardStatus(id, loadingAgents, results, errors, sequenceGate);
          const active = selected === id;
          const configured = id === 'predict' ? status?.groq_configured : status?.configured;
          return (
            <div
              key={id}
              className={`bg-white border rounded-[6px] p-4 flex flex-col gap-3 transition ${
                active ? 'border-[#09090B] ring-1 ring-[#09090B]/20' : 'border-[#E2E8F0]'
              }`}
            >
              <button type="button" onClick={() => setSelected(id)} className="text-left flex flex-col gap-2">
                <div className="flex items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <Icon className="w-4 h-4 text-[#09090B]" strokeWidth={1.5} />
                    <span className="font-semibold text-[#0F172A]">{item.title[langIndex]}</span>
                  </div>
                  <span className={`text-[11px] font-medium px-2 py-0.5 rounded-[4px] ${
                    state === 'running' ? 'bg-[#F4F4F5] text-[#09090B]' :
                    state === 'needs_approval' ? 'bg-[#FEF3C7] text-[#B45309]' :
                    state === 'queued' ? 'bg-[#F4F4F5] text-[#475569]' :
                    state === 'done' ? 'bg-[#DCFCE7] text-[#16A34A]' :
                    state === 'error' ? 'bg-[#FEE2E2] text-[#DC2626]' :
                    'bg-[#F1F5F9] text-[#64748B]'
                  }`}>
                    {state === 'running' && <RefreshCw className="w-3 h-3 inline animate-spin mr-1" strokeWidth={1.5} />}
                    {statusLabel(state)}
                  </span>
                </div>
                <p className="text-[12px] text-[#64748B] leading-relaxed line-clamp-3">
                  {item.goal[langIndex]}
                </p>
              </button>

              {errors[id] && (
                <div className="text-[12px] text-[#DC2626]">
                  {errors[id]}
                  {!sequenceActive && (
                    <button type="button" onClick={() => handleTriggerRun(id)} className="ml-2 font-medium underline">
                      Retry
                    </button>
                  )}
                </div>
              )}

              {results[id] && !errors[id] && (
                <p className="text-[12px] text-[#475569] line-clamp-2">
                  {results[id]?.[id]?.summary || 'Result ready — select card for full report.'}
                </p>
              )}

              <button
                type="button"
                onClick={() => handleTriggerRun(id)}
                disabled={sequenceActive || anyRunning || !configured || !historyQuery.trim()}
                className="mt-auto vp-btn vp-btn-secondary self-start"
              >
                {loadingAgents?.[id] ? (
                  <RefreshCw className="w-4 h-4 animate-spin" strokeWidth={1.5} />
                ) : (
                  <Send className="w-4 h-4" strokeWidth={1.5} />
                )}
                <span>Run this agent only</span>
              </button>
            </div>
          );
        })}
      </section>

      <div className={selected === 'predict' ? 'contents' : 'hidden'} aria-hidden={selected !== 'predict'}>
        <PredictChat
          groqConfigured={Boolean(status?.groq_configured)}
          groqConsent={true}
          onUseForRunAll={(text) => setHistoryQuery(text)}
        />
      </div>

      {/* ── SELECTED AGENT DETAIL ── */}
      <section className="flex flex-col gap-6">
        <div className="flex flex-col gap-6">
          <div>
            <h3 className="text-[16px] font-semibold text-[#0F172A]">
              {current.title[langIndex]} Protocol
            </h3>
            <p className="text-[14px] text-[#475569] mt-1">
              {current.goal[langIndex]}
            </p>
          </div>

          <div className="grid grid-cols-1 md:grid-cols-2 gap-6 py-4 border-t border-b border-[#E2E8F0]">
            <div>
              <div className="text-[12px] uppercase font-medium text-[#64748B] tracking-wider mb-1">
                Telemetry ingestion & inputs
              </div>
              <p className="text-[14px] text-[#334155] leading-relaxed">
                {current.data[langIndex]}
              </p>
            </div>
            <div>
              <div className="text-[12px] uppercase font-medium text-[#64748B] tracking-wider mb-1">
                Advisory output & officer checks
              </div>
              <p className="text-[14px] text-[#334155] leading-relaxed">
                {current.output[langIndex]}
              </p>
            </div>
          </div>

          {selected === 'prepare' && <OperationsCalendar calendar={operationsPlan} model="Rainfall plan" />}
        </div>

        {selectedResult && (
          <section className="flex flex-col gap-6 pt-6 border-t border-[#E2E8F0]">
            <div className="flex items-center justify-between">
              <h3 className="text-[16px] font-semibold text-[#0F172A]">
                Intelligence Report
              </h3>
              <span className="vp-mono text-[12px] text-[#64748B]">
                {selectedResult.generated_at && new Date(selectedResult.generated_at).toLocaleString()}
              </span>
            </div>

            {selected === 'predict' && (
              <div className="flex flex-col gap-6">
                <div>
                  <div className="text-[12px] uppercase font-medium text-[#64748B] tracking-wider mb-1">
                    Summary
                  </div>
                  <p className="text-[14px] text-[#0F172A] leading-relaxed">
                    {selectedResult.predict?.summary}
                  </p>
                </div>
                <ModelForecastPanel forecasts={selectedResult.model_forecasts} />

                <div className="flex flex-col gap-2">
                  <div className="text-[12px] uppercase font-medium text-[#64748B] tracking-wider">
                    {assessmentLabels.title}
                  </div>
                  <div className="flex flex-col divide-y divide-[#E2E8F0] border-t border-b border-[#E2E8F0]">
                    {(selectedResult.predict?.zone_assessments || []).map((item) => {
                      const badge = levelBadge(item.level);
                      return (
                        <div key={item.zone_id} className="py-3 flex flex-col gap-1">
                          <div className="flex items-center justify-between">
                            <span className="font-medium text-[#0F172A] text-[14px]">{zoneName(item.zone_id)}</span>
                            <span
                              className="px-2 py-0.5 rounded-[4px] text-[12px] font-semibold uppercase"
                              style={{ backgroundColor: badge.bg, color: badge.text }}
                            >
                              {assessmentLabels[item.level] || item.level}
                            </span>
                          </div>
                          <p className="text-[14px] text-[#475569]">{item.evidence}</p>
                          <div className="text-[12px] text-[#09090B]">
                            Officer check: {item.officer_check}
                          </div>
                        </div>
                      );
                    })}
                  </div>
                </div>

                {(selectedResult.predict?.focus_zones || []).length > 0 && (
                  <div className="flex flex-col gap-2">
                    <div className="text-[12px] uppercase font-medium text-[#64748B] tracking-wider">
                      Focus zones
                    </div>
                    <div className="flex flex-col divide-y divide-[#E2E8F0] border-t border-b border-[#E2E8F0]">
                      {selectedResult.predict.focus_zones.map((item, idx) => (
                        <div key={`${item.zone_id}-${idx}`} className="py-2.5 flex flex-col gap-1">
                          <span className="font-medium text-[#0F172A] text-[14px]">{zoneName(item.zone_id)}</span>
                          <p className="text-[14px] text-[#475569]">{item.observation}</p>
                          <div className="text-[12px] text-[#09090B]">
                            Recommended check: {item.officer_check}
                          </div>
                        </div>
                      ))}
                    </div>
                  </div>
                )}
              </div>
            )}

            {selected === 'prepare' && (
              <div className="flex flex-col gap-6">
                <div>
                  <div className="text-[12px] uppercase font-medium text-[#64748B] tracking-wider mb-1">
                    Readiness summary
                  </div>
                  <p className="text-[14px] text-[#0F172A] leading-relaxed">
                    {selectedResult.prepare?.summary}
                  </p>
                </div>
                <ModelForecastPanel forecasts={selectedResult.model_forecasts} />

                <div className="flex flex-col gap-2">
                  <div className="text-[12px] uppercase font-medium text-[#64748B] tracking-wider">
                    Evacuation routes
                  </div>
                  {(selectedResult.evacuation_routes || []).length === 0 && (
                    <p className="text-[13px] text-[#64748B]">No evacuation route was calculated for this run.</p>
                  )}
                  {(selectedResult.evacuation_routes || []).map((route) => {
                    const ready = route.status === 'road_network' && route.geometry;
                    const km = Number(route.distance_meters);
                    const mins = Number(route.duration_seconds);
                    return (
                      <button
                        key={route.zone_id || route.message}
                        type="button"
                        onClick={() => onShowEvacuationRoute?.(route)}
                        className="text-left rounded-[6px] border border-[#E2E8F0] px-3 py-2 hover:bg-[#F8FAFC]"
                      >
                        <div className="flex items-center justify-between gap-2">
                          <span className="font-medium text-[#0F172A] text-[14px]">{route.zone_name || 'Hotspot'}</span>
                          <span className={`text-[11px] font-medium ${ready ? 'text-[#16A34A]' : 'text-[#B45309]'}`}>
                            {ready ? (route.freshness === 'stale' ? 'Stale road network' : 'Road network') : 'Unavailable'}
                          </span>
                        </div>
                        <p className="text-[12px] text-[#475569] mt-1">
                          {ready
                            ? `${route.shelter_name} · ${Number.isFinite(km) ? `${(km / 1000).toFixed(1)} km` : 'distance not available'} · ${Number.isFinite(mins) ? `${Math.round(mins / 60)} min` : 'time not available'}`
                            : (route.message || 'Road-network routing is unavailable. No route was invented.')}
                        </p>
                        <p className="text-[11px] text-[#64748B] mt-1">
                          {route.source || 'OSRM'}
                          {route.fetched_at ? ` · ${new Date(route.fetched_at).toLocaleString()}` : ''}
                        </p>
                      </button>
                    );
                  })}
                  <p className="text-[12px] text-[#64748B]">Showing a route on the map does not dispatch anyone. Officer approval is still required.</p>
                </div>

                <div className="flex flex-col divide-y divide-[#E2E8F0] border-t border-b border-[#E2E8F0]">
                  {(selectedResult.prepare?.readiness_actions || []).map((item, idx) => (
                    <div key={idx} className="py-3 flex flex-col gap-1">
                      <span className="font-medium text-[#0F172A] text-[14px]">
                        {item.zone_id ? zoneName(item.zone_id) : 'Citywide'} · {item.action}
                      </span>
                      <p className="text-[14px] text-[#475569]">{item.reason}</p>
                      <div className="text-[12px] text-[#09090B]">
                        Officer verification: {item.officer_check}
                      </div>
                    </div>
                  ))}
                </div>

                <button
                  onClick={onReviewPreparation}
                  className="self-start text-[14px] font-medium text-[#09090B] hover:underline flex items-center gap-1.5"
                >
                  <span>Review prepositioning recommendations</span>
                  <ArrowRight className="w-4 h-4" strokeWidth={1.5} />
                </button>
              </div>
            )}

            {selected === 'respond' && (
              <div className="flex flex-col gap-6">
                <div>
                  <div className="text-[12px] uppercase font-medium text-[#64748B] tracking-wider mb-1">
                    Situation summary
                  </div>
                  <p className="text-[14px] text-[#0F172A] leading-relaxed">
                    {selectedResult.respond?.summary}
                  </p>
                </div>
                <ModelForecastPanel forecasts={selectedResult.model_forecasts} />

                <div className="flex flex-col divide-y divide-[#E2E8F0] border-t border-b border-[#E2E8F0]">
                  {(selectedResult.respond?.priorities || []).map((item, idx) => (
                    <div key={idx} className="py-3 flex flex-col gap-1.5">
                      <span className="font-medium text-[#0F172A] text-[14px]">
                        {item.zone_id ? zoneName(item.zone_id) : 'Citywide'} · {item.situation}
                      </span>
                      <ul className="list-disc pl-5 text-[14px] text-[#475569] space-y-1">
                        {item.recommended_steps?.map((step, i) => (
                          <li key={i}>{step}</li>
                        ))}
                      </ul>
                      <div className="text-[12px] text-[#09090B] pt-1">
                        Officer verification: {item.officer_check}
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            )}

            <div className="flex items-center gap-2 pt-2 text-[12px] text-[#64748B]">
              <ShieldCheck className="w-4 h-4 text-[#16A34A]" strokeWidth={1.5} />
              <span>Advisory recommendations only. Officer review and approval is required prior to dispatch.</span>
            </div>
            {selected === 'prepare' && (selectedResult.operations_calendar || selectedResult.prepare?.operations_calendar)?.events?.length > 0 && <><p className="text-[12px] font-medium text-[#B45309]">Additional draft from the Prepare agent. Officer approval is still required.</p><OperationsCalendar calendar={selectedResult.operations_calendar || selectedResult.prepare?.operations_calendar} model={selectedResult.model || selectedResult.provider} /></>}
            {selected === 'respond' && <RespondSmsPanel draft={selectedResult.respond?.sms_draft} model={selectedResult.model || selectedResult.provider} testMode={status?.sms_test_mode ?? true} sender={status?.sms_sender} />}
          </section>
        )}
      </section>
    </div>
  );
}

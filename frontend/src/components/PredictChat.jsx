import React, { useEffect, useRef, useState } from 'react';
import { RefreshCw, Send } from 'lucide-react';
import { useLanguage } from '../i18n.jsx';
import { fetchPredictConversation, sendPredictChat, startPredictConversation } from '../api';

const STORAGE_KEY = 'vanta.predictChat.conversationId';
const FORECAST_ORDER = ['rainfall', 'heavy_rain', 'heatwave', 'cyclone'];

function transcriptForRunAll(turns) {
  const bits = turns.slice(-6).map((turn) => {
    const who = turn.role === 'officer' ? 'Officer' : 'Predict';
    const text = String(turn.content || '').replace(/\s+/g, ' ').trim().slice(0, 320);
    return text ? `${who}: ${text}` : '';
  }).filter(Boolean);
  return `Predict chat (advisory context only, not a dispatch order): ${bits.join(' | ')}`.slice(0, 1500);
}

function CompactForecasts({ forecasts, unavailableLabel }) {
  if (!forecasts || typeof forecasts !== 'object') return null;
  const cards = FORECAST_ORDER.map((id) => forecasts[id]).filter(Boolean);
  if (!cards.length) return null;
  return (
    <ul className="mt-2 flex flex-col gap-1 border-t border-[#E2E8F0] pt-2">
      {cards.map((card) => (
        <li key={card.id || card.name} className="text-[12px] text-[#475569] leading-relaxed">
          <span className="font-medium text-[#0F172A]">{card.name || card.id}: </span>
          {card.available
            ? (card.headline || '')
            : `${unavailableLabel} ${card.unavailable_reason || ''}`.trim()}
          {card.confidence ? ` · ${card.confidence}` : ''}
        </li>
      ))}
    </ul>
  );
}

export default function PredictChat({
  groqConfigured = false,
  groqConsent = false,
  onUseForRunAll,
}) {
  const { language, t } = useLanguage();
  const [conversationId, setConversationId] = useState('');
  const [turns, setTurns] = useState([]);
  const [draft, setDraft] = useState('');
  const [loading, setLoading] = useState(false);
  const [loadingHistory, setLoadingHistory] = useState(false);
  const [starting, setStarting] = useState(false);
  const [error, setError] = useState('');
  const [copied, setCopied] = useState(false);
  const bottomRef = useRef(null);

  useEffect(() => {
    let stored = '';
    try {
      stored = sessionStorage.getItem(STORAGE_KEY) || '';
    } catch {
      stored = '';
    }
    if (!stored) return undefined;
    let cancelled = false;
    setLoadingHistory(true);
    fetchPredictConversation(stored)
      .then((payload) => {
        if (cancelled) return;
        setConversationId(payload.conversation_id || stored);
        setTurns(Array.isArray(payload.turns) ? payload.turns : []);
      })
      .catch((err) => {
        try {
          sessionStorage.removeItem(STORAGE_KEY);
        } catch {
          /* ignore */
        }
        if (!cancelled && err.status !== 404) setError(err.message || t('predictChatError'));
      })
      .finally(() => {
        if (!cancelled) setLoadingHistory(false);
      });
    return () => {
      cancelled = true;
    };
  }, [t]);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ block: 'nearest' });
  }, [turns, loading]);

  const remember = (id) => {
    if (!id) return;
    try {
      sessionStorage.setItem(STORAGE_KEY, id);
    } catch {
      /* ignore quota / private mode */
    }
  };

  const handleNew = async () => {
    if (loading || starting) return;
    setError('');
    setCopied(false);
    setStarting(true);
    try {
      const payload = await startPredictConversation(language);
      setConversationId(payload.conversation_id || '');
      setTurns([]);
      setDraft('');
      remember(payload.conversation_id);
    } catch (err) {
      setError(err.message || t('predictChatError'));
    } finally {
      setStarting(false);
    }
  };

  const handleSend = async (event) => {
    event?.preventDefault();
    const text = draft.trim();
    if (!text || loading || starting) return;
    if (!groqConfigured) {
      setError(t('predictChatKey'));
      return;
    }
    if (!groqConsent) {
      setError(t('predictChatConsent'));
      return;
    }
    setLoading(true);
    setError('');
    setCopied(false);
    try {
      const payload = await sendPredictChat({
        message: text,
        conversationId: conversationId || null,
        language,
        confirmGroqProcessing: true,
      });
      setConversationId(payload.conversation_id || '');
      setTurns(Array.isArray(payload.history) ? payload.history : []);
      setDraft('');
      remember(payload.conversation_id);
    } catch (err) {
      setError(err.message || t('predictChatError'));
    } finally {
      setLoading(false);
    }
  };

  const handleUse = () => {
    if (!onUseForRunAll || !turns.some((turn) => turn.role === 'predict')) return;
    onUseForRunAll(transcriptForRunAll(turns));
    setCopied(true);
  };

  const sendDisabled = loading || starting || !draft.trim() || !groqConfigured || !groqConsent;
  const hasPredictReply = turns.some((turn) => turn.role === 'predict');

  return (
    <section className="bg-white border border-[#E2E8F0] rounded-[6px] p-6 flex flex-col gap-4" aria-label={t('predictChatTitle')}>
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h3 className="text-[16px] font-semibold text-[#0F172A]">{t('predictChatTitle')}</h3>
          <p className="text-[14px] text-[#475569] mt-1 max-w-3xl">{t('predictChatHint')}</p>
        </div>
        <button type="button" onClick={handleNew} disabled={loading || starting} className="vp-btn vp-btn-secondary">
          {starting ? <RefreshCw className="w-4 h-4 animate-spin" strokeWidth={1.5} /> : null}
          <span>{t('predictChatNew')}</span>
        </button>
      </div>

      <div className="flex flex-col gap-3 max-h-96 overflow-y-auto pr-1" aria-live="polite">
        {loadingHistory && <p className="text-[14px] text-[#64748B]">{t('predictChatLoading')}</p>}
        {!loadingHistory && turns.length === 0 && (
          <p className="text-[14px] text-[#64748B]">{t('predictChatEmpty')}</p>
        )}
        {turns.map((turn) => {
          const mine = turn.role === 'officer';
          return (
            <div
              key={turn.id || `${turn.role}-${turn.seq}`}
              className={`max-w-[90%] rounded-[6px] px-3 py-2 ${
                mine
                  ? 'self-end bg-[#09090B] text-white'
                  : 'self-start border border-[#E2E8F0] bg-white text-[#0F172A]'
              }`}
            >
              <div className={`text-[11px] uppercase tracking-wide mb-1 ${mine ? 'text-white/70' : 'text-[#64748B]'}`}>
                {mine ? t('predictChatYou') : 'Predict'}
              </div>
              <p className="text-[14px] whitespace-pre-wrap leading-relaxed">{turn.content}</p>
              {!mine && (
                <>
                  <CompactForecasts forecasts={turn.model_forecasts} unavailableLabel={t('predictChatUnavailable')} />
                  {turn.sources_note && (
                    <p className="text-[12px] text-[#64748B] mt-2 leading-relaxed">{turn.sources_note}</p>
                  )}
                  {turn.history_omitted && (
                    <p className="text-[12px] text-[#64748B] mt-2">{t('predictChatTrimmed')}</p>
                  )}
                </>
              )}
            </div>
          );
        })}
        {loading && <p className="text-[14px] text-[#475569]">{t('predictChatLoading')}</p>}
        <div ref={bottomRef} />
      </div>

      {error && (
        <p className="text-[13px] text-[#DC2626]" role="alert">{error}</p>
      )}

      <form onSubmit={handleSend} className="flex flex-col gap-2">
        <label htmlFor="predict-chat-input" className="text-[12px] font-medium text-[#475569]">
          {t('predictChatYou')}
        </label>
        <textarea
          id="predict-chat-input"
          value={draft}
          rows={3}
          onChange={(event) => setDraft(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === 'Enter' && !event.shiftKey) {
              event.preventDefault();
              handleSend(event);
            }
          }}
          placeholder={t('predictChatPlaceholder')}
          disabled={loading || starting}
          className="w-full min-h-[88px] resize-y rounded-[6px] border border-[#E2E8F0] bg-white px-3 py-2 text-[14px] text-[#0F172A] outline-none focus:border-[#09090B]"
        />
        <div className="flex flex-wrap items-center justify-between gap-3">
          <p className="text-[12px] text-[#64748B] max-w-xl">{t('predictChatAdvisory')}</p>
          <button type="submit" disabled={sendDisabled} className="vp-btn vp-btn-primary">
            {loading ? <RefreshCw className="w-4 h-4 animate-spin" strokeWidth={1.5} /> : <Send className="w-4 h-4" strokeWidth={1.5} />}
            <span>{t('predictChatSend')}</span>
          </button>
        </div>
        {!groqConfigured && <p className="text-[12px] text-[#B45309]">{t('predictChatKey')}</p>}
        {groqConfigured && !groqConsent && <p className="text-[12px] text-[#B45309]">{t('predictChatConsent')}</p>}
      </form>

      <div className="flex flex-col gap-1">
        <button
          type="button"
          onClick={handleUse}
          disabled={!hasPredictReply}
          className="self-start text-[14px] font-medium text-[#09090B] underline disabled:no-underline disabled:text-[#94A3B8]"
        >
          {t('predictChatUseForRun')}
        </button>
        {copied && <p className="text-[12px] text-[#475569]">{t('predictChatCopied')}</p>}
      </div>
    </section>
  );
}

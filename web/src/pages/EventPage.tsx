import { SponsorButton } from "../ads/SponsorSheet";
import { useEffect, useRef, useState } from "react";
import { Link, useLocation, useNavigate, useParams } from "react-router-dom";
import { SaveAlertButton } from "../alerts/SaveAlertButton";
import { useAlertText } from "../alerts/i18n";
import { isGone, useEvent, useLoadShare } from "../api";
import { genreLabel, type Strings } from "../i18n";
import type { Alternative, Ticket } from "../types";
import { forecastAt, Weather } from "../Weather";
import { PlanButton } from "../plans/PlanButton";
import { EveningPlan } from "../evening/EveningPlan";
import { EventText } from "../event_text/EventText";
import { PlaceInfo } from "../places/PlaceInfo";
import { MapLinks } from "../places/MapLinks";
import { SaveButton } from "../saved/SaveButton";
import { EventCoupons } from "../coupons/EventCoupons";
import { EventPinButton } from "../home_pins/PinButtons";
import { EventStats } from "../popularity/EventStats";
import { LineupPlayer } from "../artist_links/ArtistPlayer";
import { abroadTime, AddToCalendar, countryName, eventPath, freshness, Img, IsraelTime, label, Loader, money, priceLabel, Share, sized, sourceName, useT, useTitle, venuePath, when } from "../ui";
import { cleanTitle, EventFaq, eventFaq, relativeDay, shortAddress } from "./eventLook";
import { Trending } from "./Home";

export default function EventPage() {
  const { id = "" } = useParams();
  const { t, lang } = useT();
  const navigate = useNavigate();
  const [loaded, onProgress] = useLoadShare();
  const { data: e, error, isError, isPending } = useEvent(id, onProgress);
  useTitle(e ? cleanTitle(e.title, e.venue_name) : undefined);
  // One address per event: an old /event/<slug> link, or a duplicate listing's, shows as its short /e/<code>.
  const location = useLocation();
  const canonical = e?.code ? eventPath(e) : null;
  useEffect(() => {
    if (canonical && location.pathname !== canonical) navigate(canonical + location.search + location.hash, { replace: true });
  }, [canonical]); // eslint-disable-line react-hooks/exhaustive-deps
  const back = () => (history.state?.idx > 0 ? navigate(-1) : navigate("/"));
  const alertText = useAlertText();
  const [more, setMore] = useState(false);

  if (isError && isGone(error)) {
    // 410: the event is over (past events are purged); 404: no such event.
    const ended = error.message.startsWith("410");
    return (
      <main className="wrap">
        <section className="ended" role="status">
          <div className="ended-ticket" aria-hidden>
            <span className="ended-stub" />
            <span className="ended-lines"><i /><i /><i /></span>
            {ended && <b className="ended-stamp">{t.endedStamp}</b>}
          </div>
          <h1>{ended ? t.endedTitle : t.missingTitle}</h1>
          <p>{ended ? t.endedSub : t.eventMissing}</p>
          <div className="ended-cta">
            <Link className="buy" to="/">{t.eventGoneCta}</Link>
            <Link className="f-pill" to="/tonight">{t.endedTonight}</Link>
            <Link className="f-pill" to="/weekend">{t.endedWeekend}</Link>
          </div>
        </section>
        <Trending rows={3} />
      </main>
    );
  }
  if (isError) return <p className="msg wrap">{t.error}</p>;
  if (isPending) return <Loader progress={loaded || undefined} />;

  // Our stored copies only: the browser never loads a picture from the source site.
  const images = e.images.flatMap((i) => (i.stored_url ? [i.stored_url] : []));
  const hero = images[0] ?? e.image_url ?? e.cover_url;
  // Sites often add a tiny share-preview copy of the poster (a WhatsApp thumbnail); it isn't gallery material.
  // ponytail: size heuristic, not a content match; perceptual-hash dedup at download if real extras get dropped.
  const gallery = e.images.slice(1).filter((i) => i.stored_url && (!i.size_bytes || i.size_bytes > 40_000)).map((i) => i.stored_url as string);
  // The best offer across the duplicate listings, as on the cards: the page said "from ₪359" (tickchak) while
  // Muzi and Ticketmaster, badged "Cheapest" below it, sold from ₪199 (Berry Sakharof, 2026-11-11).
  const price = priceLabel(
    {
      ...e,
      min_price: e.group_min_price ?? e.min_price,
      has_free_entry: e.group_has_free_entry ?? e.has_free_entry,
      entry_type: e.group_entry_type ?? e.entry_type,
    },
    t,
    e.tickets,
  );
  // The other ticket site with the lowest price, when it beats the main listing's: badged "Cheapest".
  // One card per site (a party often has several promoter links on the same site): its cheapest priced one.
  // Second-hand marketplaces (viagogo, SwapTix...) apart from the box offices; "Cheapest" only among box offices.
  // One card per seller; and one per shared inventory. Some sellers are white-labels of the same ticketing
  // platform and resell the identical seat pool (israelshow / kzattarbut / ticketsi / kupatbravo all sell the
  // same Kartisim seance), so within one event their id shares the source_event_id after the first ":". Keeping
  // them all showed "sold out" beside "₪66" for the very same seats. ponytail: id suffix, not a purchase key.
  const invKey = (a: Alternative) => a.id.slice(a.id.indexOf(":") + 1);
  const priced = (a: Alternative) => a.min_price != null || a.has_free_entry;
  const perSite = [...(e.alternatives ?? [])]
    .filter((a) => a.source !== e.source)
    .sort((a, b) => Number(a.is_sold_out) - Number(b.is_sold_out) || (a.min_price ?? Infinity) - (b.min_price ?? Infinity))
    .filter((a, i, all) => all.findIndex((b) => b.source === a.source) === i)
    .filter((a, i, all) => all.findIndex((b) => invKey(b) === invKey(a)) === i);
  // When the event is already available at a real price (on this listing or another seller), drop the sellers
  // that would only read "sold out" or "price on site": such a badge beside a priced, in-stock one looks wrong.
  const haveOffer =
    (!e.is_sold_out && ((e.group_min_price ?? e.min_price) != null || (e.group_has_free_entry ?? e.has_free_entry))) ||
    perSite.some((a) => !a.resale && !a.is_sold_out && priced(a));
  const firsthand = perSite.filter((a) => !a.resale && (!haveOffer || (!a.is_sold_out && priced(a))));
  const secondhand = perSite.filter((a) => a.resale && !a.is_sold_out); // viagogo often has no seller at all
  const cheapest = firsthand.filter((a) => !a.is_sold_out && a.min_price != null && (e.min_price == null || a.min_price < e.min_price))
    .sort((a, b) => a.min_price! - b.min_price!)[0]?.id;
  const time = { hour: "2-digit", minute: "2-digit" } as const;
  const title = cleanTitle(e.title, e.venue_name);
  const soon = relativeDay(e, t);
  const street = shortAddress(e, lang);
  // "Get tickets · from ₪119" when there is a price to pay; a free or unpriced event keeps "to the event's page".
  const paid = !!price && (e.group_entry_type ?? e.entry_type) !== "free";
  // Its day in Israel time, as the hour beside it (an evening in New York is the next morning here).
  const dateTile = e.local_date && (
    <span className="date-tile" aria-hidden>
      <small>{when(e, t, { month: "short" })}</small>
      <b>{when(e, t, { day: "numeric" })}</b>
    </span>
  );
  const buyLabel = paid ? <>{t.buyTickets} <b className="buy-price">{price}</b></> : t.buy;
  const liveTickets = e.tickets.filter((k) => k.status !== "sold_out");
  const goneTickets = e.tickets.filter((k) => k.status === "sold_out");
  // "Cheapest" on a ticket only when there is a choice: two on-sale prices that differ.
  const onSalePriced = liveTickets.filter((k) => k.status === "on_sale" && (k.is_free || k.price != null));
  const ticketPrice = (k: Ticket) => (k.is_free ? 0 : k.price!);
  const cheapTicket = new Set(onSalePriced.map(ticketPrice)).size > 1
    ? onSalePriced.reduce((a, b) => (ticketPrice(b) < ticketPrice(a) ? b : a))
    : undefined;

  return (
    <article className="event">
      <div className="e-backdrop" style={hero ? { backgroundImage: `url("${sized(hero, 640)}")` } : undefined} aria-hidden />
      <div className="wrap e-wrap">
        <button className="back" onClick={back}>{lang === "he" ? "→" : "←"} {t.back}</button>

        {!e.is_listed && <p className="e-notice warn" role="status">⚠ {t.unlisted}</p>}
        {freshness(e) === "updated" && e.offers_changed_at && (
          <p className="e-notice" role="status">
            ↻ {t.updatedAgo(Math.floor((Date.now() - new Date(e.offers_changed_at).getTime()) / 3600000))}
          </p>
        )}

        <div className="e-top">
          <Poster hero={hero} more={gallery} title={e.title} />

          <div className="e-info">
            <div className="tags">
              {e.genres.map((g) => <span key={g} className="tag">{genreLabel(lang, g)}</span>)}
              {!!e.min_age && <span className="tag age">{t.age(e.min_age)}</span>}
              {(e.group_entry_type ?? e.entry_type) !== "unknown" && (() => { const et = e.group_entry_type ?? e.entry_type; return <span className={"tag entry " + et}>{label(t.entry, et)}</span>; })()}
              {e.is_sold_out && <span className="tag sold">{t.soldOut}</span>}
            </div>
            <h1 dir="auto">{title}</h1>
            <EventStats e={e} />

            <ul className="facts">
              <li><i>📅</i>{when(e, t, { weekday: "long", day: "numeric", month: "long" })}{soon && <em className="soon">{soon}</em>}</li>
              {e.time_known !== false && <li>
                <i>🕘</i>
                {/* Each time isolated, the range in the page's direction: in Hebrew the start sits on the right. */}
                <span dir={lang === "he" ? "rtl" : "ltr"}>
                  <bdi>{when(e, t, time)}</bdi>
                  {e.end_at && <> – <bdi>{when(e, t, time, e.end_at)}</bdi></>}
                  {/* The slot is the venue's evening / night: abroad it would contradict the Israel hour. */}
                  {e.time_slot && !abroadTime(e) && ` · ${label(t.slots, e.time_slot)}`}
                </span>
                <IsraelTime e={e} />
              </li>}
              <Weather lat={e.latitude} lng={e.longitude} city={e.city} start={forecastAt(e)} zone={e.time_zone} full />
              {(e.venue_name || e.address) && (
                <li>
                  <i>📍</i>
                  <span>
                    {e.venue_name ? <Link to={venuePath(e.venue_name)}>{e.venue_name}</Link> : null}
                    {[e.venue_name ? "" : null, street, e.city, countryName(e.country, lang) || null].filter((x) => x != null && x !== undefined).join(" · ")}{" "}
                    <MapLinks place={e} label={t.map} />
                  </span>
                </li>
              )}
              {e.organizer && <li><i>🎤</i>{t.organizer}: {e.organizer}</li>}
            </ul>

            {/* The ticket links in one block: the main site, the other box offices, second-hand folded, the terms. */}
            <div className="buy-box">
              <a className="buy" href={`${e.url}?at=buy`} target="_blank" rel="noopener noreferrer">
                {buyLabel} ↗ <small>{sourceName(e.source)}{e.extra?.resale ? ` · ${t.resaleTag}` : ""}</small>
              </a>
              {firsthand.length > 0 && (
                <div className="alts">
                  <span>{t.alsoAt}</span>
                  {firsthand.map((a) => <AltLink key={a.id} a={a} cheap={a.id === cheapest} currency={e.currency} t={t} />)}
                </div>
              )}
              {secondhand.length > 0 && (
                <details className="alts-used">
                  <summary>{t.resaleN(secondhand.length)}</summary>
                  <div className="alts used">
                    {secondhand.map((a) => <AltLink key={a.id} a={a} cheap={false} currency={e.currency} t={t} />)}
                  </div>
                </details>
              )}
              <p className="buy-note">{t.buyNote} <Link to="/terms">{t.terms}</Link></p>
            </div>
            {/* Save and share in reach; the calendar and a group plan behind "More". */}
            <div className="e-actions">
              <SaveButton eventId={e.id} large />
              <Share path={eventPath(e)} title={e.title} />
              <button type="button" className="e-more" aria-expanded={more} onClick={() => setMore(!more)}>⋯ {t.moreActions}</button>
              {more && (
                <div className="e-more-row">
                  {e.start_at && <AddToCalendar e={e} start={e.start_at} />}
                  <PlanButton eventId={e.id} />
                </div>
              )}
            </div>
            {/* Admin only (each renders nothing for a visitor). */}
            <div className="e-admin">
              <EventPinButton event={e} />
              <SponsorButton event={e} />
            </div>
            {/* Discount codes the crowd shared, for every store selling it (partylinks.coupons). */}
            <EventCoupons eventId={e.id} />
          </div>
        </div>

        <div className="e-body">
        <div className="e-main">
        {e.description_layout && (
          <section>
            <h4>{t.about}</h4>
            <EventText layout={e.description_layout} />
          </section>
        )}

        {e.place && <PlaceInfo id={e.id} />}

        {e.lineup.length > 0 && (
          <section>
            <h4>{t.lineup}</h4>
            <LineupPlayer names={e.lineup} links={e.lineup_links} images={e.lineup_images}>
              {/* An alert per artist, not only the first (the owner's ask, 29.11.2026). */}
              <div className="lineup-alerts">
                {e.lineup.map((a) => <SaveAlertButton key={a} q={a} label={alertText.artist(a)} />)}
              </div>
            </LineupPlayer>
          </section>
        )}

        {e.tickets.length > 0 && (
          <section>
            <h4>{t.tickets}</h4>
            <ul className="tickets">
              {(goneTickets.length && liveTickets.length ? liveTickets : e.tickets).map((k, i) => (
                <TicketRow key={k.source_ticket_id ?? i} k={k} t={t} cheap={k === cheapTicket} />
              ))}
            </ul>
            {/* Sold-out tickets fold into one line, unless nothing else is left to show. */}
            {goneTickets.length > 0 && liveTickets.length > 0 && (
              <details className="t-gone">
                <summary>{t.soldOutN(goneTickets.length)}</summary>
                <ul className="tickets">
                  {goneTickets.map((k, i) => <TicketRow key={k.source_ticket_id ?? i} k={k} t={t} />)}
                </ul>
              </details>
            )}
          </section>
        )}

        <EveningPlan eventId={e.id} located={e.latitude != null && e.longitude != null && !!e.start_at} />

        <EventFaq items={eventFaq(e, t, lang)} title={t.faqTitle} />
        </div>
        {/* Desktop: the ticket link stays beside the page while reading (phones have the bottom bar). */}
        <aside className="e-side">
          <div className="e-side-card">
            <div className="e-side-head">
              {dateTile}
              <div>
                {soon && <em className="soon">{soon}</em>}
                <small>{t.readyToGo}</small>
                <b dir="auto">{title}</b>
              </div>
            </div>
            <p className="e-side-meta" dir="auto">
              {[e.time_known !== false && when(e, t, time), e.venue_name ?? e.city].filter(Boolean).join(" · ")}
            </p>
            {price && <p className="e-side-price">{e.is_sold_out ? t.soldOut : price}</p>}
            <a className="buy" href={`${e.url}?at=side`} target="_blank" rel="noopener noreferrer">{paid ? t.buyTickets : t.buy} ↗</a>
          </div>
        </aside>
        </div>
      </div>
      {/* Phones: price + the ticket link stay in reach while reading lineup, tickets and description. */}
      <div className="buy-bar">
        {dateTile}
        <div>
          <b>{e.is_sold_out ? t.soldOut : price}</b>
          <small>{soon && <em className="soon">{soon}</em>}{sourceName(e.source)}</small>
        </div>
        <a className="buy" href={`${e.url}?at=bar`} target="_blank" rel="noopener noreferrer">{paid ? t.buyTickets : t.buy} ↗</a>
      </div>
    </article>
  );
}

/** The poster, and the event's other pictures behind it: swipe (or the dots) through them. */
function Poster({ hero, more, title }: { hero: string | null | undefined; more: string[]; title: string }) {
  const { t } = useT();
  const strip = useRef<HTMLDivElement>(null);
  const [at, setAt] = useState(0);
  const n = more.length + 1;
  const go = (i: number) => {
    const el = strip.current;
    const slide = el?.children[i] as HTMLElement | undefined;
    if (el && slide) el.scrollTo({ left: slide.offsetLeft - el.offsetLeft, behavior: "smooth" });
  };
  const onScroll = () => {
    const el = strip.current;
    if (el) setAt(Math.round(Math.abs(el.scrollLeft) / el.clientWidth));
  };
  return (
    <div className="e-poster">
      <div className="e-shots" ref={strip} onScroll={n > 1 ? onScroll : undefined}>
        <Img src={sized(hero, 960)} alt={title} className="e-img" text={title} eager />
        {more.map((src) => <Img key={src} src={sized(src, 960)} alt="" className="e-img" />)}
      </div>
      {n > 1 && (
        <div className="e-dots">
          {Array.from({ length: n }, (_, i) => (
            <button key={i} type="button" className={i === at ? "on" : undefined} aria-label={t.photoN(i + 1, n)}
              aria-current={i === at || undefined} onClick={() => go(i)} />
          ))}
        </div>
      )}
    </div>
  );
}

function AltLink({ a, cheap, currency, t }: { a: Alternative; cheap: boolean; currency: string; t: Strings }) {
  return (
    <a className={"alt" + (cheap ? " cheap" : "")} href={`${a.url}?at=alt`} target="_blank" rel="noopener noreferrer">
      <b>{sourceName(a.source)}</b>
      <small>{a.is_sold_out ? t.soldOut : priceLabel({ ...a, currency }, t, a.tickets) || t.priceOnSite}</small>
      {cheap && <em>{t.cheapest}</em>} ↗
    </a>
  );
}

function TicketRow({ k, t, cheap = false }: { k: Ticket; t: Strings; cheap?: boolean }) {
  const price = k.is_free || k.price === 0 ? t.free : k.price != null ? money(k.price, k.currency, t.locale) : "";
  const notes = [
    label(t.status, k.status),
    k.pay_at_door && t.payAtDoor,
    k.admits > 1 && t.admits(k.admits),
    k.remaining != null && t.remaining(k.remaining),
    k.price_rounds.length > 1 && `${t.rounds}: ${k.price_rounds.map((p) => money(p, k.currency, t.locale)).join(" → ")}`,
  ].filter(Boolean);
  return (
    <li className={"ticket" + (k.status !== "on_sale" ? " off" : "") + (cheap ? " cheap" : "")}>
      <div>
        <b dir="auto">{k.name}</b>
        <small>{notes.join(" · ")}</small>
        {k.description && <small dir="auto">{k.description}</small>}
      </div>
      <div className="t-price">
        <b>{price}</b>
        {cheap && <em>{t.cheapest}</em>}
        {k.service_fee ? <small>+{money(k.service_fee, k.currency, t.locale)} {t.fee}</small> : null}
      </div>
    </li>
  );
}

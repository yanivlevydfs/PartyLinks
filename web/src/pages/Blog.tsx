// Magazine: guides that rank in search, with live event lists inside the articles.
// The server renders the same URLs (title, BlogPosting / FAQ JSON-LD) for crawlers.
import type { MouseEvent } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { useEvents, useLoadShare, usePost, usePosts } from "../api";
import type { PostBlock, PostSummary } from "../types";
import { Card, CardSkeletons, Hero, Img, Loader, sized, useT, useTitle } from "../ui";
import NotFound from "./NotFound";

// A post's date is a calendar day ("2026-10-20", parsed as UTC midnight): shown in UTC, or a reader west
// of UTC (New York) would see the day before.
const day = (iso: string, locale: string) => new Date(iso).toLocaleDateString(locale, { timeZone: "UTC" });

function PostCard({ p, featured }: { p: PostSummary; featured?: boolean }) {
  const { t, lang } = useT();
  return (
    <Link className={"post-card" + (featured ? " featured" : "")} to={`/blog/${p.slug}`}>
      <Img src={sized(p.image, 640)} alt="" className="post-img" />
      <div className="post-card-body" lang={p.lang} dir={p.lang === "he" ? "rtl" : "ltr"}>
        <span className="post-cat">{p.category[lang]}</span>
        <h3>{p.title}</h3>
        <p>{p.description}</p>
        <small>{day(p.date, t.locale)} · {t.blog.minutes(p.read_minutes)}</small>
      </div>
    </Link>
  );
}

export function BlogIndex() {
  const { category } = useParams();
  const { t, lang } = useT();
  const allQuery = usePosts(lang); // categories (with counts) come from the unfiltered list
  const all = allQuery.data;
  const [loaded, onProgress] = useLoadShare();
  const q = usePosts(lang, category, onProgress);
  const name = all?.categories.find((c) => c.key === category)?.[lang];
  useTitle(name ? `${name} · ${t.blog.title}` : t.blog.title);
  const [first, ...rest] = q.data?.items ?? [];
  return (
    <>
      {/* A category's page: its name comes with the list; the loader stands in the title until then (not "Blog" first). */}
      <Hero title={name ?? t.blog.title} pending={!!category && allQuery.isPending}>
        <p className="sub">{t.blog.intro}</p>
      </Hero>
      <main className="wrap">
        <nav className="chips filters" aria-label={t.nav.blog}>
          <Link className={"chip" + (!category ? " on" : "")} to="/blog">{t.blog.all}</Link>
          {allQuery.isPending && <Loader small />}
          {all?.categories.map((c) => (
            <Link key={c.key} className={"chip" + (c.key === category ? " on" : "")} to={`/blog/category/${c.key}`}>
              {c[lang]} <small>{c.posts}</small>
            </Link>
          ))}
        </nav>
        {q.isPending && <Loader progress={loaded || undefined} />}
        {q.isError && <p className="msg">{t.error}</p>}
        {q.data?.items.length === 0 && <p className="msg">{t.blog.empty}</p>}
        {first && <PostCard p={first} featured />}
        <div className="post-grid">{rest.map((p) => <PostCard key={p.slug} p={p} />)}</div>
      </main>
    </>
  );
}

/** A live list inside an article; hidden when nothing matches right now. Until it answers, its cards' place (the
 *  embed's page size) holds skeleton cards: the article's text under it does not move down when the list arrives. */
function LiveEvents({ params, shown }: { params: Record<string, string>; shown?: number }) {
  const q = useEvents(params);
  // As many card places as the server found when it sent the post (none for an empty list), else the page size.
  const n = Math.min(shown ?? Infinity, Number(params.page_size) || 6);
  if (q.isPending) return n ? <div className="grid post-events" aria-busy="true"><CardSkeletons n={n} /></div> : null;
  const items = q.data?.pages[0]?.items ?? [];
  if (items.length === 0) return null;
  return <div className="grid post-events">{items.map((e) => <Card key={e.id} e={e} />)}</div>;
}

function Block({ b }: { b: PostBlock }) {
  return "events" in b ? <LiveEvents params={b.events} shown={b.shown} /> : <div dangerouslySetInnerHTML={{ __html: b.html }} />;
}

export function BlogPost() {
  const { slug = "" } = useParams();
  const { t, lang } = useT();
  const navigate = useNavigate();
  const [loaded, onProgress] = useLoadShare();
  const q = usePost(slug, lang, onProgress);
  const p = q.data;
  const dir = p?.lang === "he" ? "rtl" : "ltr";
  useTitle(p?.title);

  // Links inside the article HTML are plain <a>: keep internal ones in the app.
  const onClick = (e: MouseEvent) => {
    const a = (e.target as HTMLElement).closest("a");
    const href = a?.getAttribute("href");
    // "//host" and "/\host" leave the site: react-router 6 would follow them (GHSA-wrjc-x8rr-h8h6).
    if (href && /^\/(?![/\\])/.test(href) && !e.metaKey && !e.ctrlKey) {
      e.preventDefault();
      navigate(href);
    }
  };

  if (q.isError) return <NotFound />;
  if (!p) return <Loader progress={loaded || undefined} />;
  return (
    <>
      <Hero title={p.title}>
        <p className="sub">
          <Link to={`/blog/category/${p.category.key}`}>{p.category[lang]}</Link> ·{" "}
          <time dateTime={p.date}>{day(p.date, t.locale)}</time> · {t.blog.minutes(p.read_minutes)}
        </p>
      </Hero>
      <main className="wrap post-layout">
        {p.toc.length > 1 && (
          <nav className="post-toc" aria-label={t.blog.toc}>
            <b>{t.blog.toc}</b>
            <ol lang={p.lang} dir={dir}>{p.toc.map((h) => <li key={h.id}><a href={`#${h.id}`}>{h.title}</a></li>)}</ol>
          </nav>
        )}
        <article className="post" lang={p.lang} dir={dir} onClick={onClick}>
          <p className="post-lead">{p.description}</p>
          {p.blocks.map((b, i) => <Block key={i} b={b} />)}
          {p.faq.length > 0 && (
            <section className="post-faq">
              <h2>{t.blog.faq}</h2>
              {p.faq.map((f) => (
                <details key={f.q}>
                  <summary>{f.q}</summary>
                  <p>{f.a}</p>
                </details>
              ))}
            </section>
          )}
        </article>
      </main>
      {p.related.length > 0 && (
        <section className="wrap">
          <h4 className="section-title">{t.blog.related}</h4>
          <div className="post-grid">{p.related.map((r) => <PostCard key={r.slug} p={r} />)}</div>
        </section>
      )}
    </>
  );
}

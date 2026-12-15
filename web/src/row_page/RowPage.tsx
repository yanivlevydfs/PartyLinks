// /row/<key>: every event a home row is about (the row's title on the home page opens it in a new tab), with the
// site's full filter counted within it. The server knows what the row is (GET /events?row=<key>), so an admin's
// change of a row changes its page too.
import { useParams } from "react-router-dom";
import { ScopedEvents } from "../filter_scope/ScopedEvents";
import NotFound from "../pages/NotFound";
import { Hero, useT, useTitle } from "../ui";

export default function RowPage() {
  const { t } = useT();
  const { key = "" } = useParams();
  const title = key === "trending" ? t.trending : (t.rails as Record<string, readonly string[]>)[key]?.[0];
  useTitle(title);
  if (!title) return <NotFound />;
  return (
    <>
      <Hero title={title} />
      <main className="wrap">
        <ScopedEvents key={key} base={{ row: key }} />
      </main>
    </>
  );
}

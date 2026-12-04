// Mirrors the FastAPI response models in src/partylinks/api.py.
export interface EventSummary {
  id: string;
  slug: string | null;
  code?: string | null; // the short link /e/<code>
  source: string;
  source_event_id: string;
  url: string;
  title: string;
  start_at: string | null;
  end_at: string | null;
  time_known: boolean; // false: the seller gave a date only
  time_zone: string | null; // venue abroad: its own zone (null = Israel's)
  local_date: string | null;
  day_of_week: string | null;
  time_slot: string | null;
  area: string | null;
  is_weekend: boolean | null;
  venue_name: string | null;
  venue_slug: string | null;
  address: string | null;
  city: string | null;
  latitude: number | null;
  longitude: number | null;
  country: string | null;
  in_target_city: boolean | null;
  genres: string[];
  event_types: string[];
  lineup: string[];
  min_age: number | null;
  image_url: string | null;
  cover_url: string | null;
  currency: string;
  min_price: number | null;
  max_price: number | null;
  entry_type: "free" | "paid" | "free_and_paid" | "unknown";
  has_free_entry: boolean;
  is_sold_out: boolean;
  free_sold_out: boolean;
  has_discount?: boolean;
  /** Community coupons shown for it, over every store of its group (partylinks.coupons). */
  coupons?: number;
  /** Set on a paid card at the top of the results (GET /events?sponsored=true): the placement's event id. */
  sponsored?: string | null;
  /** A search of names found it only in the description (an artist named in a bio, say). */
  in_text?: boolean;
  last_seen_at: string;
  first_seen_at: string;
  is_listed: boolean;
  offers_changed_at: string | null;
  // Across duplicate listings of the same event (see api.py EventSummary).
  listings?: number;
  sources?: string[];
  group_min_price?: number | null;
  group_has_free_entry?: boolean;
  group_entry_type?: EventSummary["entry_type"];
  /** Saved hearts and page views (one per visitor a day), see web/src/popularity. */
  likes?: number;
  views?: number;
  /** A place's listing (a bar's happy hour, an escape room): one card per place, see partylinks.placecards. */
  place?: boolean;
  /** The place's offer: "1+1 על שתייה". */
  deal?: string | null;
  /** The place's prices, ₪ to ₪₪₪₪ as 1-4. */
  price_level?: number | null;
  /** The place's rating and reviews (Google's, via HappyTLV), neighbourhood, and an Ontopo match. */
  rating?: number | null;
  reviews?: number | null;
  hood?: string | null;
  bookable?: boolean;
  /** The price before a drop in the last few days (partylinks.smartrails): shown struck through. */
  was_price?: number | null;
  pinned?: boolean; // pinned by the owner to the home rows: shown first (partylinks.home_pins)
  is_sponsored?: boolean; // paid right now (events.is_sponsored): pinned or a sponsored placement
  /** A film's release date in Israel, "2026-11-26": on the new-films home row only (home_rails.films). */
  released?: string | null;
  /** A weekly line (partylinks.lines): its weekday, "thursday". */
  weekly?: string | null;
  /** Free entry until then (any listing of the event). */
  group_free_entry_until?: string | null;
}

export interface TextBlock {
  kind: "p" | "h" | "ul";
  dir: "rtl" | "ltr";
  text: string;
  items: string[];
  /** A list whose lines open with their own mark (emoji, a name): no bullets. */
  plain: boolean;
}

export interface DescriptionLayout {
  blocks: TextBlock[];
  /** Long enough to open behind "read more". */
  collapse: boolean;
}

export interface Ticket {
  source_ticket_id: string | null;
  name: string;
  description: string | null;
  kind: string;
  status: string;
  price: number | null;
  service_fee: number | null;
  total_price: number | null;
  original_price: number | null;
  price_rounds: number[];
  currency: string;
  admits: number;
  is_free: boolean;
  pay_at_door: boolean;
  is_sold_out: boolean;
  is_active: boolean;
  remaining: number | null;
}

export interface EventImage {
  id: number;
  url: string;
  stored_url: string | null;
  size_bytes: number | null;
}

export interface EventDetail extends EventSummary {
  /** Lineup name -> its music / social links (artist_links); names without links left out. */
  lineup_links?: Record<string, { service: string; url: string }[]>;
  /** Lineup name -> its photo (artist profiles); names without one left out. */
  lineup_images?: Record<string, string>;
  /** The description in paragraphs, headings and lists (partylinks.event_text). */
  description_layout?: DescriptionLayout | null;
  description: string | null;
  organizer: string | null;
  /** extra.resale: this listing itself is second-hand. */
  extra?: { resale?: boolean };
  artists: string[];
  tickets: Ticket[];
  images: EventImage[];
  alternatives?: Alternative[];
  /** Visitors on its page in the last few minutes (0 below the admin's minimum). */
  watching?: number;
}

/** Another store selling the same event. */
export interface Alternative {
  id: string;
  source: string;
  url: string;
  min_price: number | null;
  max_price: number | null;
  entry_type: EventSummary["entry_type"];
  has_free_entry: boolean;
  is_sold_out: boolean;
  /** A second-hand marketplace (viagogo, SwapTix, Ticket Place). */
  resale?: boolean;
  tickets?: Ticket[];
}

export interface EventPage {
  total: number;
  page: number;
  page_size: number;
  items: EventSummary[];
  /** A search that found nothing: the closest known name that finds something. */
  did_you_mean?: string | null;
  widened?: "date" | "place" | "spelling" | null; // nothing found: the search without its date / place words, or respelled
  widened_q?: string | null;
}

/** GET /events/sponsored: paid placements per physical side, in the admin's order. */
export interface SponsoredRails {
  right: EventSummary[];
  left: EventSummary[];
  /** Seconds per spotlight on each side (settings ads.rotate_*). */
  rotate?: Partial<Record<"right" | "left", number>>;
}

/** A map pin (GET /events/map): just what its popup shows. */
export type MapEvent = Pick<EventSummary, "id" | "slug" | "code" | "title" | "start_at" | "end_at" | "time_known" | "time_zone" | "local_date" | "venue_name" | "source" | "sources"> & {
  latitude: number;
  longitude: number;
};

export interface MapPins {
  items: MapEvent[];
  unplaced: number; // matching events without coordinates
}

export interface Facet {
  value: string;
  events: number;
  area?: string; // venues / cities: region of the country
  // Artists only: verified profile curated by a ticket site (Go-Out, Eventer, Mevalim...).
  verified?: boolean;
  image_url?: string;
  kind?: string; // dj / producer / singer
  genre?: string;
  spotify_url?: string;
  profile_url?: string;
  links?: string[]; // Instagram, YouTube, SoundCloud, website...
  members?: string[]; // genre families (the filter's groups): their genres, in order
}

export interface Categories {
  genres: Facet[];
  dates: Facet[];
  days_of_week: Facet[];
  time_slots: Facet[];
  areas: Facet[];
  regions: Facet[];
  entry_types: Facet[];
  venues: Facet[];
  cities: Facet[];
  countries?: Facet[]; // ISO codes, events abroad
  lineup: Facet[];
  event_types: Facet[];
  sources: Facet[];
  genre_groups?: Facet[]; // the genre filter's families, in screen order
  genre_families?: Record<string, string[]>; // umbrella genre -> its sub-genres
  genre_aliases?: Record<string, string[]>; // a genre's other names (search.synonyms): the picker finds it by them
}

export interface PostCategory {
  key: string;
  he: string;
  en: string;
  posts?: number;
}

export interface PostSummary {
  slug: string;
  title: string;
  description: string;
  date: string;
  updated: string;
  category: PostCategory;
  image: string | null;
  read_minutes: number;
  lang: "he" | "en"; // Hebrew when the post has no English version yet
}

export interface PostList {
  categories: PostCategory[];
  items: PostSummary[];
}

/** A post body: HTML chunks and live event lists (an /events query). */
export type PostBlock = { html: string } | { events: Record<string, string>; shown?: number }; // shown: its cards now (the server)

export interface Post extends PostSummary {
  blocks: PostBlock[];
  toc: { id: string; title: string }[];
  faq: { q: string; a: string }[];
  related: PostSummary[];
}

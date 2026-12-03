-- =============================================================================
--  Fajr Streak - Supabase Database Schema
--  Run this whole file in: Supabase Dashboard > SQL Editor > New query  ->  Run
-- =============================================================================

-- ----------------------------------------------------------------------------
-- 1) PROFILES  (one row per authenticated Supabase Auth user)
-- ----------------------------------------------------------------------------
create table if not exists public.profiles (
  id          uuid primary key references auth.users (id) on delete cascade,
  name        text not null check (char_length(name) between 1 and 60),
  email       text not null unique,
  friend_code text not null unique check (friend_code ~ '^[A-Z0-9]{6}$'),
  avatar_url  text,                                   -- storage path, e.g. "<userid>/avatar.jpg"
  timezone    text not null default 'UTC',            -- IANA timezone, e.g. Asia/Karachi
  created_at  timestamptz not null default now()
);

-- ----------------------------------------------------------------------------
-- 2) FRIENDSHIPS  (two rows per friendship: A->B and B->A)
-- ----------------------------------------------------------------------------
create table if not exists public.friendships (
  user_id    uuid not null references public.profiles (id) on delete cascade,
  friend_id  uuid not null references public.profiles (id) on delete cascade,
  created_at timestamptz not null default now(),
  primary key (user_id, friend_id)
);

create index if not exists friendships_friend_idx on public.friendships (friend_id);

-- ----------------------------------------------------------------------------
-- 3) FRIEND REQUESTS  (sender/receiver names are snapshotted so a user can
--    see who requested them before the friendship is accepted)
-- ----------------------------------------------------------------------------
create table if not exists public.friend_requests (
  id            uuid primary key default gen_random_uuid(),
  sender_id     uuid not null references public.profiles (id) on delete cascade,
  receiver_id   uuid not null references public.profiles (id) on delete cascade,
  sender_name   text not null,
  receiver_name text not null,
  created_at    timestamptz not null default now()
);

create index if not exists friend_requests_receiver_idx on public.friend_requests (receiver_id);

-- ----------------------------------------------------------------------------
-- 4) FAJR ATTENDANCE  (one row per user per Fajr date)
-- ----------------------------------------------------------------------------
create table if not exists public.attendances (
  id               uuid primary key default gen_random_uuid(),
  user_id          uuid not null references public.profiles (id) on delete cascade,
  attendance_date  date not null,
  photo_path       text,                              -- storage path, e.g. "<userid>/2026-12-02.jpg" (null after 30-day expiry)
  thumb_path       text,                              -- thumbnail path, e.g. "<userid>/thumbs/2026-12-02.jpg" (null after 30-day expiry)
  photo_expired_at timestamptz,                       -- set when expired photos are cleaned up after 30 days
  created_at       timestamptz not null default now(),
  unique (user_id, attendance_date)                   -- prevents duplicate daily submission
);

-- Idempotent migration for existing attendances tables
alter table public.attendances alter column photo_path drop not null;
alter table public.attendances add column if not exists thumb_path text;
alter table public.attendances add column if not exists photo_expired_at timestamptz;

create index if not exists attendances_user_date_idx on public.attendances (user_id, attendance_date desc);
create index if not exists attendances_expiry_idx on public.attendances (created_at) where photo_path is not null or thumb_path is not null;

-- ----------------------------------------------------------------------------
-- 4b) SADAQAH PROOFS  (₹10 or ₹20 penalty / bill photo for a Fajr date)
-- ----------------------------------------------------------------------------
create table if not exists public.sadaqah_proofs (
  id              uuid primary key default gen_random_uuid(),
  user_id         uuid not null references public.profiles (id) on delete cascade,
  missed_date     date not null,
  amount_inr      integer not null check (amount_inr in (10, 20)),
  screenshot_path text not null,
  note            text check (note is null or char_length(note) <= 140),
  created_at      timestamptz not null default now(),
  unique (user_id, missed_date)
);

create index if not exists sadaqah_proofs_user_date_idx on public.sadaqah_proofs (user_id, missed_date desc);
create index if not exists sadaqah_proofs_created_idx on public.sadaqah_proofs (created_at desc);

-- ----------------------------------------------------------------------------
-- 4c) SNAP VIEWS  (tracks up to 2 views per friend per snap)
-- ----------------------------------------------------------------------------
create table if not exists public.snap_views (
  attendance_id uuid not null references public.attendances (id) on delete cascade,
  viewer_id     uuid not null references public.profiles (id) on delete cascade,
  view_count    integer not null default 1 check (view_count >= 1),
  viewed_at     timestamptz not null default now(),
  primary key (attendance_id, viewer_id)
);

alter table public.snap_views add column if not exists view_count integer not null default 1;

create index if not exists snap_views_viewer_idx on public.snap_views (viewer_id);

-- ----------------------------------------------------------------------------
-- 5) SECURITY DEFINER RPC  - lets a user look up a friend code WITHOUT being
--    able to read other users' profiles (RLS blocks direct reads).
--    Returns only id + name for an exact friend-code match.
-- ----------------------------------------------------------------------------
create or replace function public.get_profile_by_friend_code(code text)
returns table (id uuid, name text)
language sql
security definer
set search_path = public
as $$
  select p.id, p.name
  from public.profiles p
  where p.friend_code = upper(code)
  limit 1;
$$;

-- ----------------------------------------------------------------------------
-- 5b) AUTOMATIC PROFILE CREATION TRIGGER ON auth.users
--     Creates a matching public.profiles row automatically inside Postgres
--     whenever a new Auth user is registered (works whether email confirmation
--     is enabled or disabled), while keeping profiles RLS strict.
-- ----------------------------------------------------------------------------
create or replace function public.handle_new_user()
returns trigger
language plpgsql
security definer
set search_path = public
as $$
declare
  v_alphabet constant text := 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789';
  v_code     text;
  v_name     text;
  v_email    text;
  v_tz       text;
  i          int;
  attempt    int;
begin
  v_name := left(coalesce(nullif(trim(new.raw_user_meta_data->>'name'), ''), 'Friend'), 60);
  v_email := lower(trim(coalesce(new.email, '')));
  v_tz := coalesce(nullif(trim(new.raw_user_meta_data->>'timezone'), ''), 'UTC');

  for attempt in 1..20 loop
    v_code := '';
    for i in 1..6 loop
      v_code := v_code || substr(v_alphabet, floor(random() * length(v_alphabet))::int + 1, 1);
    end loop;

    begin
      insert into public.profiles (id, name, email, friend_code, timezone)
      values (new.id, v_name, v_email, v_code, v_tz)
      on conflict (id) do nothing;
      return new;
    exception
      when unique_violation then
        if exists (select 1 from public.profiles where id = new.id) then
          return new;
        end if;
        if exists (select 1 from public.profiles where email = v_email) then
          return new;
        end if;
        -- Otherwise friend_code collided; loop and try a new 6-char code.
    end;
  end loop;

  raise exception 'Could not generate a unique friend_code for user %', new.id;
end;
$$;

revoke all on function public.handle_new_user() from public;

drop trigger if exists on_auth_user_created on auth.users;
create trigger on_auth_user_created
  after insert on auth.users
  for each row execute function public.handle_new_user();

-- ----------------------------------------------------------------------------
-- 5c) SCHEMA & TABLE GRANTS (required for Supabase PostgREST roles)
-- ----------------------------------------------------------------------------
grant usage on schema public to anon, authenticated, service_role;

grant select, insert, update, delete on
  public.profiles,
  public.friendships,
  public.friend_requests,
  public.attendances,
  public.sadaqah_proofs,
  public.snap_views
to authenticated, service_role;

grant execute on function public.get_profile_by_friend_code(text) to authenticated, service_role;

-- ----------------------------------------------------------------------------
-- 6) ROW LEVEL SECURITY
-- ----------------------------------------------------------------------------
alter table public.profiles        enable row level security;
alter table public.friendships     enable row level security;
alter table public.friend_requests enable row level security;
alter table public.attendances     enable row level security;
alter table public.sadaqah_proofs  enable row level security;
alter table public.snap_views      enable row level security;

-- PROFILES
drop policy if exists "profiles_select_own" on public.profiles;
create policy "profiles_select_own"
  on public.profiles for select using (auth.uid() = id);

drop policy if exists "profiles_select_friends" on public.profiles;
create policy "profiles_select_friends"
  on public.profiles for select
  using (exists (
    select 1 from public.friendships f
    where (f.user_id = auth.uid() and f.friend_id = id)
       or (f.user_id = id and f.friend_id = auth.uid())
  ));

drop policy if exists "profiles_insert_own" on public.profiles;
create policy "profiles_insert_own"
  on public.profiles for insert with check (auth.uid() = id);

drop policy if exists "profiles_update_own" on public.profiles;
create policy "profiles_update_own"
  on public.profiles for update using (auth.uid() = id);

-- FRIENDSHIPS
drop policy if exists "friendships_select" on public.friendships;
create policy "friendships_select"
  on public.friendships for select using (auth.uid() = user_id or auth.uid() = friend_id);

drop policy if exists "friendships_insert" on public.friendships;
create policy "friendships_insert"
  on public.friendships for insert with check (auth.uid() = user_id);

drop policy if exists "friendships_delete" on public.friendships;
create policy "friendships_delete"
  on public.friendships for delete using (auth.uid() = user_id);

-- FRIEND REQUESTS
drop policy if exists "requests_select" on public.friend_requests;
create policy "requests_select"
  on public.friend_requests for select using (auth.uid() = sender_id or auth.uid() = receiver_id);

drop policy if exists "requests_insert" on public.friend_requests;
create policy "requests_insert"
  on public.friend_requests for insert with check (auth.uid() = sender_id);

drop policy if exists "requests_delete" on public.friend_requests;
create policy "requests_delete"
  on public.friend_requests for delete using (auth.uid() = sender_id or auth.uid() = receiver_id);

-- ATTENDANCES  (you may read your own + your accepted friends')
drop policy if exists "attendances_select_own" on public.attendances;
create policy "attendances_select_own"
  on public.attendances for select using (auth.uid() = user_id);

drop policy if exists "attendances_select_friends" on public.attendances;
create policy "attendances_select_friends"
  on public.attendances for select
  using (exists (
    select 1 from public.friendships f
    where f.user_id = auth.uid() and f.friend_id = attendances.user_id
  ));

drop policy if exists "attendances_insert" on public.attendances;
create policy "attendances_insert"
  on public.attendances for insert with check (auth.uid() = user_id);

drop policy if exists "attendances_update" on public.attendances;
create policy "attendances_update"
  on public.attendances for update using (auth.uid() = user_id);

-- SADAQAH PROOFS (visible to all authenticated users on their devices)
drop policy if exists "sadaqah_select_own" on public.sadaqah_proofs;
drop policy if exists "sadaqah_select_friends" on public.sadaqah_proofs;
drop policy if exists "sadaqah_select_all" on public.sadaqah_proofs;
create policy "sadaqah_select_all"
  on public.sadaqah_proofs for select using (auth.uid() is not null);

drop policy if exists "sadaqah_insert_own" on public.sadaqah_proofs;
create policy "sadaqah_insert_own"
  on public.sadaqah_proofs for insert with check (auth.uid() = user_id);

grant select, insert, update on public.snap_views to authenticated, service_role;
-- FRIEND SNAP VIEWS (up to 2 views)
drop policy if exists "snap_views_select_own" on public.snap_views;
create policy "snap_views_select_own"
  on public.snap_views for select using (auth.uid() = viewer_id);

drop policy if exists "snap_views_insert_own" on public.snap_views;
create policy "snap_views_insert_own"
  on public.snap_views for insert with check (auth.uid() = viewer_id);

drop policy if exists "snap_views_update_own" on public.snap_views;
create policy "snap_views_update_own"
  on public.snap_views for update using (auth.uid() = viewer_id);

-- ----------------------------------------------------------------------------
-- 7) STORAGE BUCKETS
--    avatars        -> public (profile pictures are not sensitive)
--    mosque-proofs  -> private (proof photos are protected, served via signed URLs)
--    sadaqah-proofs -> private (penalty screenshots served via signed URLs)
-- ----------------------------------------------------------------------------
insert into storage.buckets (id, name, public)
values ('avatars', 'avatars', true)
on conflict (id) do nothing;

insert into storage.buckets (id, name, public)
values ('mosque-proofs', 'mosque-proofs', false)
on conflict (id) do nothing;

insert into storage.buckets (id, name, public)
values ('sadaqah-proofs', 'sadaqah-proofs', false)
on conflict (id) do nothing;

-- STORAGE POLICIES (defense-in-depth; the Flask backend also enforces access)
drop policy if exists "avatars_read" on storage.objects;
create policy "avatars_read"
  on storage.objects for select
  using (bucket_id = 'avatars');

drop policy if exists "avatars_insert_own" on storage.objects;
create policy "avatars_insert_own"
  on storage.objects for insert
  with check (bucket_id = 'avatars' and auth.uid()::text = (storage.foldername(name))[1]);

drop policy if exists "avatars_update_own" on storage.objects;
create policy "avatars_update_own"
  on storage.objects for update
  using (bucket_id = 'avatars' and auth.uid()::text = (storage.foldername(name))[1]);

drop policy if exists "avatars_delete_own" on storage.objects;
create policy "avatars_delete_own"
  on storage.objects for delete
  using (bucket_id = 'avatars' and auth.uid()::text = (storage.foldername(name))[1]);

drop policy if exists "mosque_proofs_select_own" on storage.objects;
create policy "mosque_proofs_select_own"
  on storage.objects for select
  using (bucket_id = 'mosque-proofs' and auth.uid()::text = (storage.foldername(name))[1]);

drop policy if exists "mosque_proofs_insert_own" on storage.objects;
create policy "mosque_proofs_insert_own"
  on storage.objects for insert
  with check (bucket_id = 'mosque-proofs' and auth.uid()::text = (storage.foldername(name))[1]);

drop policy if exists "mosque_proofs_delete_own" on storage.objects;
create policy "mosque_proofs_delete_own"
  on storage.objects for delete
  using (bucket_id = 'mosque-proofs' and auth.uid()::text = (storage.foldername(name))[1]);

drop policy if exists "sadaqah_proofs_select_own" on storage.objects;
create policy "sadaqah_proofs_select_own"
  on storage.objects for select
  using (bucket_id = 'sadaqah-proofs' and auth.uid()::text = (storage.foldername(name))[1]);

drop policy if exists "sadaqah_proofs_insert_own" on storage.objects;
create policy "sadaqah_proofs_insert_own"
  on storage.objects for insert
  with check (bucket_id = 'sadaqah-proofs' and auth.uid()::text = (storage.foldername(name))[1]);

drop policy if exists "sadaqah_proofs_delete_own" on storage.objects;
create policy "sadaqah_proofs_delete_own"
  on storage.objects for delete
  using (bucket_id = 'sadaqah-proofs' and auth.uid()::text = (storage.foldername(name))[1]);

-- The language each Telegram chat asked for with /language, so the bot still
-- knows it after the server restarts.

create table if not exists telegram_chats (
    chat_id bigint primary key,
    language text not null check (language in ('en', 'hi', 'or'))
);

-- Only the server's service_role key reads or writes it.
alter table telegram_chats enable row level security;

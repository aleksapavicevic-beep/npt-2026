begin;

alter table admins
    add column if not exists permission_professor boolean not null default false;

alter table contests
    add column if not exists admin_id integer;

create index if not exists ix_contests_admin_id on contests (admin_id);

do $$
begin
    if not exists (
        select 1
        from pg_constraint
        where conname = 'contests_admin_id_fkey'
    ) then
        alter table contests
            add constraint contests_admin_id_fkey
            foreign key (admin_id)
            references admins(id)
            on update cascade
            on delete set null;
    end if;
end $$;

rollback; -- change this to: commit;

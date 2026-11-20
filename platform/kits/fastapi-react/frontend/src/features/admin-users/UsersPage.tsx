import { UserCheck, UserPlus, Users, UserX } from 'lucide-react';
import { useCallback, useState, type FormEvent } from 'react';

import { ApiError } from '@/api/client';
import { DEFAULT_ROLE, ROLES, roleLabel } from '@/app/config';
import { useAuth, type User } from '@/auth/AuthContext';
import {
  Alert,
  Avatar,
  Badge,
  Button,
  Card,
  ConfirmDialog,
  DataTable,
  EmptyState,
  ErrorState,
  Field,
  Form,
  FormGrid,
  Input,
  Menu,
  MenuItem,
  Modal,
  PageHeader,
  Pagination,
  SearchField,
  Select,
  Toolbar,
  useToast,
  type Column,
} from '@/components';

import { useCreateUser, useUpdateUser, useUsers, type NewUser } from './api';

const SIZE = 20;
const BLANK: NewUser = { email: '', full_name: '', password: '', role: DEFAULT_ROLE };

/** Administrators find, add, change and deactivate the people who use the application. */
export function UsersPage() {
  const { user: me } = useAuth();
  const toast = useToast();
  const [search, setSearch] = useState('');
  const [role, setRole] = useState('');
  const [page, setPage] = useState(1);
  const [adding, setAdding] = useState(false);
  const [draft, setDraft] = useState<NewUser>(BLANK);
  const [formError, setFormError] = useState<string | null>(null);
  const [toDeactivate, setToDeactivate] = useState<User | null>(null);

  const users = useUsers({ search, role, page, size: SIZE });
  const create = useCreateUser();
  const update = useUpdateUser();

  const onSearch = useCallback((value: string) => {
    setSearch(value);
    setPage(1);
  }, []);

  async function add(event: FormEvent) {
    event.preventDefault();
    setFormError(null);
    try {
      await create.mutateAsync(draft);
      toast.success(`${draft.full_name} was added.`);
      setAdding(false);
      setDraft(BLANK);
    } catch (err) {
      setFormError(err instanceof ApiError ? err.message : 'Adding the user failed.');
    }
  }

  async function change(target: User, changes: { role?: string; is_active?: boolean }) {
    try {
      await update.mutateAsync({ id: target.id, changes });
      toast.success(`${target.full_name} was updated.`);
    } catch (err) {
      toast.error(err instanceof ApiError ? err.message : 'Updating the user failed.');
    }
  }

  const columns: Column<User>[] = [
    {
      key: 'name',
      header: 'Name',
      render: (u) => (
        <span className="cell-person">
          <Avatar name={u.full_name} size={28} />
          <span>
            <strong>{u.full_name}</strong>
            <small>{u.email}</small>
          </span>
        </span>
      ),
    },
    {
      key: 'role',
      header: 'Role',
      width: 180,
      render: (u) => (
        <Select
          controlSize="sm"
          aria-label={`Role of ${u.full_name}`}
          value={u.role}
          disabled={u.id === me?.id || update.isPending}
          onChange={(event) => change(u, { role: event.target.value })}
        >
          {ROLES.map((r) => (
            <option key={r} value={r}>
              {roleLabel(r)}
            </option>
          ))}
        </Select>
      ),
    },
    {
      key: 'status',
      header: 'Status',
      width: 110,
      render: (u) => (u.is_active ? <Badge tone="success">Active</Badge> : <Badge tone="neutral">Deactivated</Badge>),
    },
    {
      key: 'actions',
      header: '',
      width: 64,
      align: 'right',
      render: (u) =>
        u.id === me?.id ? null : (
          <Menu label={`Actions for ${u.full_name}`} size="sm">
            {u.is_active ? (
              <MenuItem icon={UserX} danger onSelect={() => setToDeactivate(u)}>
                Deactivate
              </MenuItem>
            ) : (
              <MenuItem icon={UserCheck} onSelect={() => change(u, { is_active: true })}>
                Reactivate
              </MenuItem>
            )}
          </Menu>
        ),
    },
  ];

  return (
    <>
      <PageHeader
        title="Users"
        description="Everyone who can sign in, and what their role lets them do."
        actions={
          <Button icon={UserPlus} onClick={() => setAdding(true)}>
            Add user
          </Button>
        }
      />
      <Card>
        <Toolbar>
          <SearchField value={search} onChange={onSearch} label="Search users" placeholder="Search by name or email" />
          <Select
            aria-label="Filter by role"
            value={role}
            onChange={(event) => {
              setRole(event.target.value);
              setPage(1);
            }}
          >
            <option value="">All roles</option>
            {ROLES.map((r) => (
              <option key={r} value={r}>
                {roleLabel(r)}
              </option>
            ))}
          </Select>
        </Toolbar>
        {users.isError ? (
          <ErrorState message={(users.error as Error).message} onRetry={() => users.refetch()} />
        ) : (
          <DataTable
            label="Users"
            columns={columns}
            rows={users.data?.items}
            rowKey={(u) => u.id}
            loading={users.isLoading}
            empty={
              <EmptyState
                icon={Users}
                title={search || role ? 'No users match' : 'No users yet'}
                description={search || role ? 'Try another search or role.' : 'Add the first person.'}
              />
            }
          />
        )}
        <Pagination page={page} size={SIZE} total={users.data?.total ?? 0} onChange={setPage} />
      </Card>

      <Modal
        open={adding}
        title="Add a user"
        description="They can sign in with this email and password straight away."
        onClose={() => setAdding(false)}
        footer={
          <>
            <Button variant="secondary" onClick={() => setAdding(false)}>
              Cancel
            </Button>
            <Button type="submit" form="add-user" loading={create.isPending}>
              Add user
            </Button>
          </>
        }
      >
        <Form id="add-user" onSubmit={add}>
          {formError ? <Alert tone="danger">{formError}</Alert> : null}
          <FormGrid columns={2}>
            <Field label="Full name" required>
              <Input value={draft.full_name} onChange={(e) => setDraft({ ...draft, full_name: e.target.value })} required />
            </Field>
            <Field label="Email" required>
              <Input type="email" value={draft.email} onChange={(e) => setDraft({ ...draft, email: e.target.value })} required />
            </Field>
            <Field label="Password" required hint="At least 8 characters; they can change it later.">
              <Input
                type="password"
                autoComplete="new-password"
                value={draft.password}
                onChange={(e) => setDraft({ ...draft, password: e.target.value })}
                required
              />
            </Field>
            <Field label="Role" required>
              <Select value={draft.role} onChange={(e) => setDraft({ ...draft, role: e.target.value })}>
                {ROLES.map((r) => (
                  <option key={r} value={r}>
                    {roleLabel(r)}
                  </option>
                ))}
              </Select>
            </Field>
          </FormGrid>
        </Form>
      </Modal>

      <ConfirmDialog
        open={toDeactivate !== null}
        title="Deactivate this user?"
        message={`${toDeactivate?.full_name ?? ''} will no longer be able to sign in. You can reactivate them later.`}
        confirmLabel="Deactivate"
        danger
        busy={update.isPending}
        onCancel={() => setToDeactivate(null)}
        onConfirm={async () => {
          if (toDeactivate) await change(toDeactivate, { is_active: false });
          setToDeactivate(null);
        }}
      />
    </>
  );
}

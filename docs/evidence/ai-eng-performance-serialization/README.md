# Backend serialization audit — evidence

- `01-docs-post-users.png`: Swagger `/docs` "Try it out → Execute" on `POST /users`. 201 with
  `{id, role, is_active, created_at}`; no e-mail, no password hash.
- `02-docs-post-forgot-password.png`: `POST /auth/forgot-password`. 200 with the generic `{detail}` only.
- `03-docs-get-incidents.png`: `GET /api/incidents`. The list rows omit `description` and `updated_at`.

Manual response ↔ schema check: local API on :8010 with temporary data. Each real response's keys were compared with
the properties of its schema in `/openapi.json`.

```
POST /users                 schema=RegisteredUser    keys=['created_at', 'id', 'is_active', 'role']  match=True
GET /auth/me                schema=CurrentAccount    keys=['email', 'profile', 'role']               match=True
   {"email":"manual@example.com","role":"user","profile":{"name":"Manual","phone":null,"address":null}}
GET /profiles/me            schema=ProfileOut        keys=['address', 'name', 'phone']               match=True
POST /auth/forgot-password  schema=Detail            keys=['detail']                                 match=True
POST /api/incidents         schema=Incident          keys=[... 'description', ... 'updated_at']      match=True
GET /api/incidents          schema=IncidentListItem  keys=['branch','category','created_at','id','origin','status','title'] match=True
GET /api/incidents/summary  schema=IncidentSummary   keys=['by_branch','by_category','by_origin','by_status','total'] match=True
POST /suppliers             schema=Supplier          keys=[... 'notes', ... 'updated_at']            match=True
GET /suppliers              schema=SupplierListItem  keys=[... no notes, no updated_at]              match=True
```

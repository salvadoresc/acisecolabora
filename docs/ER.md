# AciseColabora entity relationship diagram

```mermaid
erDiagram
    USERS ||--o{ WORKSPACES : owns
    USERS ||--o{ WORKSPACE_MEMBERS : joins
    WORKSPACES ||--o{ WORKSPACE_MEMBERS : has
    WORKSPACES ||--o{ DOCUMENTS : contains
    USERS ||--o{ DOCUMENTS : creates
    DOCUMENTS ||--o{ DOCUMENT_PERMISSIONS : grants
    USERS ||--o{ DOCUMENT_PERMISSIONS : receives
    DOCUMENTS ||--o{ DOCUMENT_VERSIONS : records
    USERS ||--o{ DOCUMENT_VERSIONS : authors
    DOCUMENT_VERSIONS o|--o{ DOCUMENT_VERSIONS : restored_from
    WORKSPACES ||--o{ AUDIT_LOGS : records
    USERS ||--o{ AUDIT_LOGS : acts

    USERS {
        int id PK
        string email UK
        string password_hash
        string account_type
        datetime created_at
    }
    WORKSPACES {
        int id PK
        string name
        int owner_id FK
        datetime created_at
    }
    WORKSPACE_MEMBERS {
        int id PK
        int workspace_id FK
        int user_id FK
        string status
        datetime joined_at
    }
    DOCUMENTS {
        int id PK
        int workspace_id FK
        string title
        text current_content
        int created_by FK
        int revision
        datetime created_at
        datetime updated_at
        datetime deleted_at
    }
    DOCUMENT_PERMISSIONS {
        int id PK
        int document_id FK
        int user_id FK
        string role
    }
    DOCUMENT_VERSIONS {
        int id PK
        int document_id FK
        int version_number
        text content
        int author_id FK
        datetime created_at
        int source_version_id FK
    }
    AUDIT_LOGS {
        int id PK
        int workspace_id FK
        int actor_id FK
        string action
        string resource_type
        int resource_id
        datetime created_at
    }
```

`workspace_members` is unique by `(workspace_id, user_id)`, `document_permissions` by `(document_id, user_id)`, and `document_versions` by `(document_id, version_number)`. Document deletion sets `deleted_at`; rows and versions remain for audit. `audit_logs.resource_id` is an integer reference interpreted with `resource_type`, not a foreign key to multiple tables.

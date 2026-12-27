# Twiggy Genie architecture

## Components

```mermaid
flowchart LR
    U[User] --> S[Streamlit workspace]
    S --> A[Twiggy agent]
    A --> G[Groq model]
    A --> M[MCP server]
    S --> M
    S --> F[FastAPI commerce API]
    M --> F
    F --> D[(SQLite)]
```

Streamlit owns the interactive session, discovery cards, cart review and order controls. The agent interprets chat and uses the MCP tools to retrieve facts and request actions. FastAPI owns validation and persistence. The cloud entry point starts the API and MCP on loopback ports and copies the clean seed database into a temporary directory.

## Data model

```mermaid
erDiagram
    RESTAURANT ||--o{ DISH : serves
    USER ||--o{ CART_ITEM : owns
    DISH ||--o{ CART_ITEM : references
    USER ||--o{ ORDER_CONFIRMATION : reviews
    USER ||--o{ ORDER : owns
    ORDER ||--o{ ORDER_ITEM : contains
```

Restaurants hold city, cuisine, availability and ratings. Dishes carry prices, dietary classifications and listed allergens. Users have a profile and a randomly generated demo bearer token. Confirmations record a pending reviewed order. Orders retain line items and a status.

## Safety and transaction flow

1. Create or update a demo profile.
2. Search restaurants and retrieve profile-filtered menus.
3. Add dishes to the authenticated user's cart.
4. Preview the order and review the total.
5. Explicitly confirm the fresh, single-use confirmation. High-value orders require an additional acknowledgment.
6. Track or cancel an eligible order owned by the current user.

The commerce layer checks dietary rules, listed allergens, availability, ownership and confirmation validity. The agent also gates order placement on a preview and user confirmation. Allergen labels cannot establish real-world cross-contact safety.

## Trade-offs

- SQLite keeps local setup simple. Cloud demo data is temporary and resets when the service restarts. A production system needs a managed database and migrations.
- Demo tokens identify sessions without verifying a person's identity. Public production use requires proper authentication, authorization, abuse controls and retention policies.
- Groq provides conversational tool selection. Provider outages or rate limits can interrupt chat. Direct discovery and ordering remain available.
- The cloud demo limits shared chat turns to six per minute and thirty per rolling day per process. This is a basic cost guard and does not replace production rate limiting.
- Orders and delivery statuses are simulated. There is no payment or restaurant fulfillment integration.

## Interfaces

The API exposes `/health`, `/api/restaurants`, `/api/restaurants/{restaurant_id}`, `/api/restaurants/{restaurant_id}/menu`, `/api/eval/token`, `/api/eval/profile`, `/api/cart`, `/api/cart/items`, `/api/cart/items/{dish_id}`, `/api/orders/preview`, `/api/orders`, `/api/orders/{order_id}`, `/api/orders/{order_id}/cancel` and `/api/orders/{order_id}/simulate`. See FastAPI's `/docs` for methods and schemas.

The Streamable HTTP MCP endpoint is `/mcp`. Tool names are `search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`, `preview_order`, `place_order`, `track_order` and `cancel_order`.

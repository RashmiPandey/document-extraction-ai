# OAuth2 Integration with Authentik for AIDA AD Login

This document describes the OAuth2 integration that enables users to authenticate through Authentik and then get verified against AIDA.

## Overview

The OAuth2 integration provides a seamless single sign-on (SSO) experience where:

1. Users click "Sign In with Authentik" on the login page
2. They are redirected to Authentik for authentication
3. Authentik redirects back with an authorization code
4. The backend exchanges the code for user information
5. The backend derives AD identity from the user's email
6. The backend logs into AIDA with a service account
7. The backend calls AIDA's networkLoginCheck to verify the user
8. If successful, the user is authenticated and redirected to the application

## Architecture

### Backend Components

- **OAuth Router** (`/api/v1/endpoints/oauth.py`): Handles OAuth2 flow
- **AIDA Client** (`/app/services/aida_client.py`): Makes calls to AIDA API
- **AIDA Service** (`/app/services/aida_service.py`): Business logic for AIDA integration

### Frontend Components

- **Login Page** (`/src/pages/auth/Login.jsx`): Shows SSO option
- **SSO Callback** (`/src/pages/auth/SSOCallback.jsx`): Handles OAuth callback

## Configuration

### Environment Variables

Add these environment variables to your `.env` file:

```bash
# Authentik Configuration
AUTHENTIK_ISSUER_URL=https://your-authentik-domain.com
AUTHENTIK_CLIENT_ID=your_client_id
AUTHENTIK_CLIENT_SECRET=your_client_secret
APP_BASE_URL=http://localhost:3000  # Frontend URL

# AIDA Configuration (existing)
AIDA_BASE_URL=http://extapi-pr6316.git.180medical.local:49493
AIDA_AUTH_USERNAME=your_service_account
AIDA_AUTH_PASSWORD=your_service_password
AIDA_ALLOWED_DOMAINS=180MEDICAL
```

### Authentik Setup

1. **Create OAuth2 Provider** in Authentik:
   - Provider Type: OAuth2/OpenID Connect
   - Name: "180Medical SSO"
   - Client ID: Set in `AUTHENTIK_CLIENT_ID`
   - Client Secret: Set in `AUTHENTIK_CLIENT_SECRET`

2. **Configure Redirect URIs**:
   - Add: `http://localhost:3000/sso-callback` (or your frontend URL)
   - Add: `http://localhost:8000/api/v1/oauth/redirect-uri` (for testing)

3. **Configure Scopes**:
   - Add "OpenID" scope mapping
   - Add "Email" scope mapping
   - Add "Profile" scope mapping

4. **Configure Claims**:
   - Ensure email and preferred_username are mapped to user attributes
   - These are used to derive AD identity

## API Endpoints

### OAuth Endpoints

- `GET /api/v1/oauth/login` - Redirect to Authentik authorization
- `GET /api/v1/oauth/callback` - Handle Authentik callback
- `GET /api/v1/oauth/redirect-uri` - Get redirect URI for Authentik configuration

### Flow Details

1. **User clicks SSO button** → Frontend redirects to `/api/v1/oauth/login`
2. **Backend redirects to Authentik** → User authenticates with Authentik
3. **Authentik redirects back** → Backend receives authorization code
4. **Backend exchanges code** → Gets user information from Authentik
5. **Backend derives AD identity** → Extracts domain and username from email
6. **Backend calls AIDA** → Uses service account to verify user
7. **Backend redirects to frontend** → With tokens or error message

## Error Handling

### Authentik Errors

- **Missing configuration**: Returns 500 with configuration error
- **Invalid state**: Returns 400 with state error
- **Missing code**: Returns 400 with code error
- **Token exchange failure**: Redirects back to login with error

### AIDA Errors

- **Service login failure**: Redirects back to login with error
- **Network login check failure**: Redirects back to login with error
- **Unexpected errors**: Redirects back to login with error

### Frontend Error Display

Errors from the backend are displayed on the login page using the `sso_error` parameter.

## Security Considerations

1. **State Parameter**: Used to prevent CSRF attacks
2. **HTTPS**: Recommended for production (Authentik requires HTTPS for OIDC)
3. **Token Storage**: Tokens are stored in sessionStorage (not persistent)
4. **Service Account**: Use a dedicated service account with minimal privileges

## Testing

### Manual Testing

1. Start the backend server
2. Start the frontend server
3. Navigate to the login page
4. Click "Sign In with Authentik"
5. Complete authentication in Authentik
6. Verify successful redirect to the application

### Testing with POC Client

The POC client in your local development directory can be used to test the OAuth flow:

```bash
cd /path/to/your/poc/client
python3 main.py
```

## Troubleshooting

### Common Issues

1. **Authentik Discovery Failed**: Check `AUTHENTIK_ISSUER_URL` is correct
2. **Invalid Redirect URI**: Ensure redirect URI is configured in Authentik
3. **Missing Claims**: Verify email and preferred_username are mapped in Authentik
4. **AIDA Authentication Failed**: Check service account credentials and network connectivity

### Debug Logging

Enable debug logging to see detailed flow information:

```bash
DEBUG=true python3 -m uvicorn app.main:app --reload
```

### Log Analysis

Look for these log patterns:
- `[oauth/callback] authentik userinfo:` - Shows received user information
- `[oauth/callback] derived identity` - Shows derived AD identity
- `[AIDA] networkLoginCheck` - Shows AIDA verification results

## Future Enhancements

1. **Real Token Generation**: Replace dummy tokens with JWT tokens
2. **User Management**: Create/update users in the database
3. **Session Management**: Implement proper session handling
4. **Refresh Tokens**: Add support for token refresh
5. **Logout Flow**: Implement SSO logout

## Integration Points

### With Existing Authentication

The OAuth integration works alongside the existing username/password authentication. Users can choose either method.

### With AIDA Integration

The OAuth flow leverages the existing AIDA integration infrastructure, reusing the same service account and verification logic.

### With Frontend

The frontend handles OAuth callbacks through the existing authentication context and token management system.
# YGH - Backend Integration Contracts

## API Endpoints

### 1. Search & Query Processing
- **POST /api/search**
  - Input: `{ "query": string, "session_id": string? }`
  - Output: `{ "id": string, "question": string, "answer": string, "sources": Source[], "follow_up_questions": string[], "session_id": string }`

### 2. Session Management
- **POST /api/sessions** - Create new session
- **GET /api/sessions/{session_id}** - Get session history
- **GET /api/sessions** - List user sessions

### 3. Follow-up Questions
- **POST /api/follow-up** 
  - Input: `{ "session_id": string, "query": string, "context": string[] }`
  - Output: Same as search endpoint

## Data Models

### Search Response
```python
class Source(BaseModel):
    title: str
    url: str
    snippet: str?

class SearchResponse(BaseModel):
    id: str
    question: str
    answer: str
    sources: List[Source]
    follow_up_questions: List[str]
    session_id: str
    timestamp: datetime

class Session(BaseModel):
    id: str
    title: str
    searches: List[SearchResponse]
    created_at: datetime
    updated_at: datetime
```

## Mock Data to Replace

### Frontend Files to Update:
1. **mockData.js** - Remove mock responses, replace with API calls
2. **SearchResultsPage.js** - Replace `simulateSearch()` with real API call
3. **HomePage.js** - Connect suggested questions to real search

### Integration Points:
1. **LLM Integration** - Use Emergent LLM key for AI responses
2. **Web Search** - Simulate web search for citation sources
3. **Session Management** - Store conversation history in MongoDB
4. **Real-time Updates** - WebSocket or polling for search progress

## Implementation Plan:
1. Set up Emergent LLM integration
2. Create search processing pipeline
3. Implement session management
4. Replace frontend mock calls
5. Add conversation context handling
6. Test multi-turn conversations

## Backend Dependencies:
- emergentintegrations (for LLM access)
- requests (for web search simulation)
- asyncio (for concurrent processing)
- websockets (for real-time updates)
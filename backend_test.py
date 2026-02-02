#!/usr/bin/env python3
"""
Backend Test Suite for YGH
Tests all backend API endpoints and functionality
"""

import asyncio
import aiohttp
import json
import uuid
import os
from datetime import datetime
from typing import Dict, Any, List
import sys

# Get backend URL from environment
BACKEND_URL = "https://brainy-search-2.preview.emergentagent.com/api"

class BackendTester:
    def __init__(self):
        self.session = None
        self.test_results = []
        self.session_id = None
        
    async def setup(self):
        """Setup test session"""
        self.session = aiohttp.ClientSession()
        print(f"🔧 Testing backend at: {BACKEND_URL}")
        
    async def cleanup(self):
        """Cleanup test session"""
        if self.session:
            await self.session.close()
            
    def log_result(self, test_name: str, success: bool, details: str = "", response_data: Any = None):
        """Log test result"""
        status = "✅ PASS" if success else "❌ FAIL"
        print(f"{status} {test_name}")
        if details:
            print(f"   Details: {details}")
        if response_data and not success:
            print(f"   Response: {response_data}")
        print()
        
        self.test_results.append({
            "test": test_name,
            "success": success,
            "details": details,
            "response_data": response_data
        })
        
    async def test_health_check(self):
        """Test 1: Basic API Health Check"""
        try:
            async with self.session.get(f"{BACKEND_URL}/") as response:
                if response.status == 200:
                    data = await response.json()
                    if "message" in data and "YGH API" in data["message"]:
                        self.log_result("Health Check", True, f"API is running - {data['message']}")
                        return True
                    else:
                        self.log_result("Health Check", False, f"Unexpected response format", data)
                        return False
                else:
                    text = await response.text()
                    self.log_result("Health Check", False, f"HTTP {response.status}", text)
                    return False
        except Exception as e:
            self.log_result("Health Check", False, f"Connection error: {str(e)}")
            return False
            
    async def test_ai_search_functionality(self):
        """Test 2: AI Search Functionality"""
        test_query = "What is artificial intelligence?"
        
        try:
            payload = {
                "query": test_query,
                "session_id": None  # Let it create a new session
            }
            
            async with self.session.post(
                f"{BACKEND_URL}/search",
                json=payload,
                headers={"Content-Type": "application/json"}
            ) as response:
                
                if response.status == 200:
                    data = await response.json()
                    
                    # Check required fields
                    required_fields = ["id", "question", "answer", "sources", "follow_up_questions", "session_id", "timestamp"]
                    missing_fields = [field for field in required_fields if field not in data]
                    
                    if missing_fields:
                        self.log_result("AI Search - Response Format", False, f"Missing fields: {missing_fields}", data)
                        return False
                    
                    # Validate response content
                    if data["question"] != test_query:
                        self.log_result("AI Search - Query Match", False, f"Query mismatch: expected '{test_query}', got '{data['question']}'")
                        return False
                    
                    if not data["answer"] or len(data["answer"]) < 50:
                        self.log_result("AI Search - Answer Quality", False, f"Answer too short or empty: {len(data.get('answer', ''))} chars")
                        return False
                    
                    if not data["sources"] or len(data["sources"]) == 0:
                        self.log_result("AI Search - Sources", False, "No sources provided")
                        return False
                    
                    if not data["follow_up_questions"] or len(data["follow_up_questions"]) == 0:
                        self.log_result("AI Search - Follow-up Questions", False, "No follow-up questions provided")
                        return False
                    
                    # Store session ID for later tests
                    self.session_id = data["session_id"]
                    
                    # Check if LLM integration is working (not just fallback)
                    if "I apologize, but I encountered an error" in data["answer"]:
                        self.log_result("AI Search - LLM Integration", False, "LLM integration failed - using fallback response")
                        return False
                    
                    self.log_result("AI Search Functionality", True, f"Successfully processed query with {len(data['sources'])} sources and {len(data['follow_up_questions'])} follow-ups")
                    return True
                    
                else:
                    text = await response.text()
                    self.log_result("AI Search Functionality", False, f"HTTP {response.status}", text)
                    return False
                    
        except Exception as e:
            self.log_result("AI Search Functionality", False, f"Request error: {str(e)}")
            return False
            
    async def test_session_management(self):
        """Test 3: Session Management"""
        # Test session creation
        try:
            payload = {"title": "Test Session"}
            async with self.session.post(
                f"{BACKEND_URL}/sessions",
                json=payload,
                headers={"Content-Type": "application/json"}
            ) as response:
                
                if response.status == 200:
                    session_data = await response.json()
                    
                    if "id" not in session_data or "title" not in session_data:
                        self.log_result("Session Creation", False, "Missing required fields in session response", session_data)
                        return False
                    
                    created_session_id = session_data["id"]
                    self.log_result("Session Creation", True, f"Created session: {created_session_id}")
                    
                    # Test session retrieval
                    async with self.session.get(f"{BACKEND_URL}/sessions/{created_session_id}") as get_response:
                        if get_response.status == 200:
                            retrieved_session = await get_response.json()
                            if retrieved_session["id"] == created_session_id:
                                self.log_result("Session Retrieval", True, f"Successfully retrieved session")
                                return True
                            else:
                                self.log_result("Session Retrieval", False, "Session ID mismatch")
                                return False
                        else:
                            text = await get_response.text()
                            self.log_result("Session Retrieval", False, f"HTTP {get_response.status}", text)
                            return False
                else:
                    text = await response.text()
                    self.log_result("Session Creation", False, f"HTTP {response.status}", text)
                    return False
                    
        except Exception as e:
            self.log_result("Session Management", False, f"Request error: {str(e)}")
            return False
            
    async def test_session_listing(self):
        """Test session listing endpoint"""
        try:
            async with self.session.get(f"{BACKEND_URL}/sessions") as response:
                if response.status == 200:
                    sessions = await response.json()
                    if isinstance(sessions, list):
                        self.log_result("Session Listing", True, f"Retrieved {len(sessions)} sessions")
                        return True
                    else:
                        self.log_result("Session Listing", False, "Response is not a list", sessions)
                        return False
                else:
                    text = await response.text()
                    self.log_result("Session Listing", False, f"HTTP {response.status}", text)
                    return False
        except Exception as e:
            self.log_result("Session Listing", False, f"Request error: {str(e)}")
            return False
            
    async def test_error_handling(self):
        """Test 4: Error Handling"""
        # Test invalid search request (empty query)
        try:
            payload = {"query": ""}
            async with self.session.post(
                f"{BACKEND_URL}/search",
                json=payload,
                headers={"Content-Type": "application/json"}
            ) as response:
                
                # Should handle empty query gracefully
                if response.status in [400, 422]:
                    self.log_result("Error Handling - Empty Query", True, f"Properly rejected empty query with HTTP {response.status}")
                elif response.status == 200:
                    data = await response.json()
                    if data.get("answer"):
                        self.log_result("Error Handling - Empty Query", True, "Handled empty query gracefully with response")
                    else:
                        self.log_result("Error Handling - Empty Query", False, "Empty query returned empty response")
                else:
                    self.log_result("Error Handling - Empty Query", False, f"Unexpected status: {response.status}")
                    
            # Test invalid session retrieval
            fake_session_id = str(uuid.uuid4())
            async with self.session.get(f"{BACKEND_URL}/sessions/{fake_session_id}") as response:
                if response.status == 404:
                    self.log_result("Error Handling - Invalid Session", True, "Properly returned 404 for non-existent session")
                    return True
                else:
                    text = await response.text()
                    self.log_result("Error Handling - Invalid Session", False, f"Expected 404, got {response.status}", text)
                    return False
                    
        except Exception as e:
            self.log_result("Error Handling", False, f"Request error: {str(e)}")
            return False
            
    async def test_database_integration(self):
        """Test 5: Database Integration"""
        if not self.session_id:
            self.log_result("Database Integration", False, "No session ID available from previous tests")
            return False
            
        try:
            # Retrieve the session that should contain our search
            async with self.session.get(f"{BACKEND_URL}/sessions/{self.session_id}") as response:
                if response.status == 200:
                    session_data = await response.json()
                    
                    if "searches" in session_data and len(session_data["searches"]) > 0:
                        search = session_data["searches"][0]
                        if search.get("question") == "What is artificial intelligence?":
                            self.log_result("Database Integration", True, f"Search successfully saved to database with {len(session_data['searches'])} searches")
                            return True
                        else:
                            self.log_result("Database Integration", False, f"Search question mismatch in database")
                            return False
                    else:
                        self.log_result("Database Integration", False, "No searches found in session")
                        return False
                else:
                    text = await response.text()
                    self.log_result("Database Integration", False, f"HTTP {response.status}", text)
                    return False
                    
        except Exception as e:
            self.log_result("Database Integration", False, f"Request error: {str(e)}")
            return False
            
    async def test_search_with_session_context(self):
        """Test search with existing session context"""
        if not self.session_id:
            self.log_result("Search with Context", False, "No session ID available")
            return False
            
        try:
            # Make a follow-up search in the same session
            payload = {
                "query": "How is AI different from machine learning?",
                "session_id": self.session_id
            }
            
            async with self.session.post(
                f"{BACKEND_URL}/search",
                json=payload,
                headers={"Content-Type": "application/json"}
            ) as response:
                
                if response.status == 200:
                    data = await response.json()
                    
                    if data["session_id"] == self.session_id:
                        self.log_result("Search with Context", True, "Successfully performed contextual search")
                        return True
                    else:
                        self.log_result("Search with Context", False, "Session ID mismatch in contextual search")
                        return False
                else:
                    text = await response.text()
                    self.log_result("Search with Context", False, f"HTTP {response.status}", text)
                    return False
                    
        except Exception as e:
            self.log_result("Search with Context", False, f"Request error: {str(e)}")
            return False
            
    async def run_all_tests(self):
        """Run all backend tests"""
        print("🚀 Starting YGH Backend Tests")
        print("=" * 50)
        
        await self.setup()
        
        try:
            # Run tests in sequence
            tests = [
                self.test_health_check,
                self.test_ai_search_functionality,
                self.test_session_management,
                self.test_session_listing,
                self.test_error_handling,
                self.test_database_integration,
                self.test_search_with_session_context
            ]
            
            passed = 0
            total = len(tests)
            
            for test in tests:
                result = await test()
                if result:
                    passed += 1
                    
            print("=" * 50)
            print(f"🏁 Test Summary: {passed}/{total} tests passed")
            
            if passed == total:
                print("🎉 All tests passed! Backend is working correctly.")
                return True
            else:
                print(f"⚠️  {total - passed} tests failed. Check the details above.")
                return False
                
        finally:
            await self.cleanup()

async def main():
    """Main test runner"""
    tester = BackendTester()
    success = await tester.run_all_tests()
    
    # Print detailed results
    print("\n📊 Detailed Test Results:")
    print("-" * 30)
    for result in tester.test_results:
        status = "✅" if result["success"] else "❌"
        print(f"{status} {result['test']}")
        if result["details"]:
            print(f"   {result['details']}")
    
    return success

if __name__ == "__main__":
    success = asyncio.run(main())
    sys.exit(0 if success else 1)
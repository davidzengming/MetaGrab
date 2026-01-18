import json
import logging
import datetime

from django.contrib.auth.models import User
from django.db import models, connection
from django_redis import get_redis_connection
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated, AllowAny, IsAdminUser
from rest_framework_simplejwt.serializers import TokenObtainPairSerializer
from rest_framework_simplejwt.views import TokenObtainPairView

from .models import Game, Genre, Developer, Forum, Thread, UserProfile, Group, Comment, Vote, Report
from .serializers import (
    GameSerializer, GenreSerializer, ThreadSerializer, ForumSerializer,
    DeveloperSerializer, UserSerializer, UserProfileSerializer, GroupSerializer,
    CommentSerializer, VoteSerializer, ReportSerializer
)
from . import redis_helpers

logger = logging.getLogger(__name__)


def get_int_param(request, param_name, source='GET', default=None, required=True):
    """Safely extract and convert an integer parameter from request."""
    try:
        if source == 'GET':
            value = request.GET.get(param_name)
        elif source == 'POST':
            value = request.POST.get(param_name)
        else:
            value = None

        if value is None:
            if required and default is None:
                raise ValueError(f"Missing required parameter: {param_name}")
            return default
        return int(value)
    except (ValueError, TypeError) as e:
        if required:
            raise ValueError(f"Invalid value for parameter {param_name}: must be an integer")
        return default


def parse_json_body(request):
    """Safely parse JSON from request body."""
    try:
        body_unicode = request.body.decode('utf-8')
        return json.loads(body_unicode)
    except (json.JSONDecodeError, UnicodeDecodeError) as e:
        raise ValueError("Invalid JSON in request body")


class MyTokenObtainPairSerializer(TokenObtainPairSerializer):
    def validate(self, attrs):
        data = super().validate(attrs)
        refresh = self.get_token(self.user)
        data['refresh'] = str(refresh)
        data['access'] = str(refresh.access_token)
        data['user_id'] = self.user.id
        data['email'] = self.user.email
        data['refresh_exp_date_epoch'] = refresh.payload['exp']
        data['access_exp_date_epoch'] = refresh.access_token.payload['exp']
        data['profile_image_url'] = self.user.userprofile.profile_image_url
        data['profile_image_width'] = str(self.user.userprofile.profile_image_width)
        data['profile_image_height'] = str(self.user.userprofile.profile_image_height)
        return data


class MyTokenObtainPairView(TokenObtainPairView):
    serializer_class = MyTokenObtainPairSerializer


class GameViewSet(viewsets.ModelViewSet):
    queryset = Game.objects.all()
    serializer_class = GameSerializer

    def get_permissions(self):
        if self.action in ['list', 'retrieve', 'get_recent_games', 'get_games_by_release_date_range',
                           'get_games_by_genre_id', 'get_games_at_epoch_time',
                           'get_games_before_epoch_time', 'get_games_after_epoch_time']:
            return [AllowAny()]
        return [IsAuthenticated()]

    @action(detail=False, methods=['get'])
    def get_recent_games(self, request, pk=None):
        try:
            serializer = redis_helpers.redis_get_all_games()
            return Response(serializer)
        except Exception as e:
            logger.error(f"Error fetching recent games: {e}")
            return Response({"error": "Failed to fetch games"}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=False, methods=['get'])
    def get_games_by_release_date_range(self, request, pk=None):
        try:
            start_month = get_int_param(request, 'start_month')
            start_year = get_int_param(request, 'start_year')
            end_month = get_int_param(request, 'end_month')
            end_year = get_int_param(request, 'end_year')

            serializer = redis_helpers.redis_get_games_by_release_range(start_year, start_month, end_year, end_month)
            return serializer
        except ValueError as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching games by release date: {e}")
            return Response({"error": "Failed to fetch games"}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=False, methods=['get'], permission_classes=[IsAuthenticated])
    def get_followed_games_by_user_id(self, request):
        try:
            user = request.user
            serializer = redis_helpers.redis_get_user_follow_games(user)
            return Response(serializer)
        except Exception as e:
            logger.error(f"Error fetching followed games: {e}")
            return Response({"error": "Failed to fetch followed games"}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=True, methods=['post'], permission_classes=[IsAuthenticated])
    def follow_game_by_game_id(self, request, pk=None):
        try:
            game = self.get_object()
            user = request.user
            user.userprofile.follow_game(game)
            redis_helpers.redis_follow_game(user, game)
            return Response(True)
        except Game.DoesNotExist:
            return Response({"error": "Game not found"}, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error following game: {e}")
            return Response({"error": "Failed to follow game"}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=True, methods=['post'], permission_classes=[IsAuthenticated])
    def unfollow_game_by_game_id(self, request, pk=None):
        try:
            game = self.get_object()
            user = request.user
            user.userprofile.unfollow_game(game)
            redis_helpers.redis_unfollow_game(user, game)
            return Response(True)
        except Game.DoesNotExist:
            return Response({"error": "Game not found"}, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error unfollowing game: {e}")
            return Response({"error": "Failed to unfollow game"}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=False, methods=['post'], permission_classes=[IsAuthenticated])
    def insert_game_history_by_user_id(self, request, pk=None):
        try:
            user_id = request.user.id
            game_id = get_int_param(request, 'game_id')
            redis_helpers.redis_insert_visited_game_by_user_id(user_id, game_id)
            return Response(True)
        except ValueError as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error inserting game history: {e}")
            return Response({"error": "Failed to update game history"}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=False, methods=['get'], permission_classes=[IsAuthenticated])
    def get_game_history_by_user_id(self, request):
        try:
            user_id = request.user.id
            prev_10_game_visited_arr = redis_helpers.redis_get_game_history_by_user_id(user_id)
            return Response({"game_history": prev_10_game_visited_arr})
        except Exception as e:
            logger.error(f"Error fetching game history: {e}")
            return Response({"error": "Failed to fetch game history"}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=False, methods=['get'])
    def get_games_by_genre_id(self, request):
        try:
            genre_id = get_int_param(request, 'genre_id')
            start = get_int_param(request, 'start')
            count = get_int_param(request, 'count')

            games_arr, has_next_page = redis_helpers.redis_get_game_list_by_genre_id_range(genre_id, start, count)
            return Response({"games_arr": games_arr, "has_next_page": has_next_page})
        except ValueError as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching games by genre: {e}")
            return Response({"error": "Failed to fetch games"}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=False, methods=['get'])
    def get_games_at_epoch_time(self, request):
        try:
            time_point_in_epoch = get_int_param(request, 'time_point_in_epoch')
            count = get_int_param(request, 'count')

            game_arr, time_scores, has_prev_page, has_next_page = redis_helpers.redis_get_game_list_at_epoch_time(time_point_in_epoch, count)
            return Response({
                "game_arr": game_arr,
                "time_scores": time_scores,
                "has_prev_page": has_prev_page,
                "has_next_page": has_next_page
            })
        except ValueError as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching games at epoch time: {e}")
            return Response({"error": "Failed to fetch games"}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=False, methods=['get'])
    def get_games_before_epoch_time(self, request):
        try:
            time_point_in_epoch = get_int_param(request, 'time_point_in_epoch')
            count = get_int_param(request, 'count')

            game_arr, time_scores, has_prev_page = redis_helpers.redis_get_game_list_by_before_epoch_time(time_point_in_epoch, count)
            return Response({"game_arr": game_arr, "time_scores": time_scores, "has_prev_page": has_prev_page})
        except ValueError as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching games before epoch: {e}")
            return Response({"error": "Failed to fetch games"}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=False, methods=['get'])
    def get_games_after_epoch_time(self, request):
        try:
            time_point_in_epoch = get_int_param(request, 'time_point_in_epoch')
            count = get_int_param(request, 'count')

            game_arr, time_scores, has_next_page = redis_helpers.redis_get_game_list_by_after_epoch_time(time_point_in_epoch, count)
            return Response({"game_arr": game_arr, "time_scores": time_scores, "has_next_page": has_next_page})
        except ValueError as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching games after epoch: {e}")
            return Response({"error": "Failed to fetch games"}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


class GenreViewSet(viewsets.ModelViewSet):
    queryset = Genre.objects.all()
    serializer_class = GenreSerializer
    permission_classes = [AllowAny]

    @action(detail=False, methods=['get'])
    def get_genres_by_range(self, request):
        try:
            start = get_int_param(request, 'start')
            count = get_int_param(request, 'count')

            genres_arr, has_next_page = redis_helpers.redis_get_genres_by_range(start, count)
            return Response({"genres_arr": genres_arr, "has_next_page": has_next_page})
        except ValueError as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching genres: {e}")
            return Response({"error": "Failed to fetch genres"}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


class DeveloperViewSet(viewsets.ModelViewSet):
    queryset = Developer.objects.all()
    serializer_class = DeveloperSerializer
    permission_classes = [AllowAny]


class ForumViewSet(viewsets.ModelViewSet):
    queryset = Forum.objects.all()
    serializer_class = ForumSerializer
    permission_classes = [AllowAny]

    @action(detail=False, methods=['get'])
    def get_forum_stats(self, request):
        try:
            game_id = get_int_param(request, 'game_id')
            user_id = request.user.id if request.user.is_authenticated else None

            is_followed, follower_count, thread_count = redis_helpers.redis_get_forum_stats(game_id, user_id)
            return Response({
                "is_followed": is_followed,
                "follower_count": follower_count,
                "thread_count": thread_count
            })
        except ValueError as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching forum stats: {e}")
            return Response({"error": "Failed to fetch forum stats"}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


class ThreadViewSet(viewsets.ModelViewSet):
    queryset = Thread.objects.all()
    serializer_class = ThreadSerializer

    def get_permissions(self):
        if self.action in ['list', 'retrieve', 'get_threads_by_game_id']:
            return [AllowAny()]
        return [IsAuthenticated()]

    @action(detail=False, methods=['post'], permission_classes=[IsAuthenticated])
    def post_thread_by_game_id(self, request, pk=None):
        try:
            game_id = get_int_param(request, 'game_id')
            forum = Forum.objects.get(pk=game_id)
            body = parse_json_body(request)

            required_fields = ['title', 'flair', 'content_string', 'content_attributes',
                             'image_urls', 'image_widths', 'image_heights']
            for field in required_fields:
                if field not in body:
                    return Response({"error": f"Missing required field: {field}"},
                                  status=status.HTTP_400_BAD_REQUEST)

            user = request.user
            new_thread = Thread.create(
                flair=body['flair'],
                title=body['title'],
                content_string=body['content_string'],
                content_attributes=body['content_attributes'],
                author=user,
                forum=forum,
                image_urls=body['image_urls'],
                image_widths=body['image_widths'],
                image_heights=body['image_heights']
            )
            new_vote = Vote.create(user, 1, new_thread, None)

            new_redis_thread = redis_helpers.redis_insert_thread(new_thread)
            new_redis_vote = redis_helpers.redis_insert_vote(new_vote, new_thread.id, None)
            redis_user = redis_helpers.redis_get_user_by_id(user.id)

            emojis_id_arr, user_arr_per_emoji_dict, emoji_reaction_count_dict, did_react_to_emoji_dict, _ = \
                redis_helpers.redis_generate_emojis_response("thread:" + str(new_thread.id), {}, user.id)

            new_redis_thread["emojis"] = {
                "emojis_id_arr": emojis_id_arr,
                "user_arr_per_emoji_dict": user_arr_per_emoji_dict,
                "emoji_reaction_count_dict": emoji_reaction_count_dict,
                "did_react_to_emoji_dict": did_react_to_emoji_dict
            }
            new_redis_thread["votes"] = [new_redis_vote]
            new_redis_thread["users"] = [redis_user]

            return Response({
                "thread_response": new_redis_thread,
                "vote_response": new_redis_vote,
                "user_response": redis_user
            })
        except Forum.DoesNotExist:
            return Response({"error": "Forum not found"}, status=status.HTTP_404_NOT_FOUND)
        except ValueError as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error creating thread: {e}")
            return Response({"error": "Failed to create thread"}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=False, methods=['get'])
    def get_threads_by_game_id(self, request):
        try:
            game_id = get_int_param(request, 'game')
            start = get_int_param(request, 'start')
            count = get_int_param(request, 'count')
            user_id = request.user.id if request.user.is_authenticated else None

            blacklisted_user_ids = []
            hidden_thread_ids = []

            if user_id:
                blacklisted_user_ids = redis_helpers.redis_get_blacklisted_user_ids_by_user_id(user_id)
                hidden_thread_ids = redis_helpers.redis_get_hidden_thread_ids_by_user_id(user_id)

            threads_response, has_next_page = redis_helpers.redis_get_threads_by_game_id(
                game_id, start, count, user_id, blacklisted_user_ids, hidden_thread_ids
            )

            return Response({
                "threads_response": threads_response,
                "has_next_page": has_next_page,
                "user_id": user_id
            })
        except ValueError as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching threads: {e}")
            return Response({"error": "Failed to fetch threads"}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


class EmojiViewSet(viewsets.ViewSet):
    permission_classes = [IsAuthenticated]

    @action(detail=False, methods=['post'])
    def add_new_emoji_by_thread_id(self, request):
        try:
            body = parse_json_body(request)
            thread_id = body.get('thread_id')
            emoji_id = body.get('emoji_id')

            if thread_id is None or emoji_id is None:
                return Response({"error": "Missing thread_id or emoji_id"}, status=status.HTTP_400_BAD_REQUEST)

            user_id = request.user.id
            is_success, new_emoji_count = redis_helpers.redis_add_emoji_by_thread_and_user_id(emoji_id, thread_id, user_id)
            return Response({"is_success": is_success, "new_emoji_count": new_emoji_count})
        except ValueError as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error adding emoji to thread: {e}")
            return Response({"error": "Failed to add emoji"}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=False, methods=['post'])
    def add_new_emoji_by_comment_id(self, request):
        try:
            body = parse_json_body(request)
            comment_id = body.get('comment_id')
            emoji_id = body.get('emoji_id')

            if comment_id is None or emoji_id is None:
                return Response({"error": "Missing comment_id or emoji_id"}, status=status.HTTP_400_BAD_REQUEST)

            user_id = request.user.id
            is_success, new_emoji_count = redis_helpers.redis_add_emoji_by_comment_and_user_id(emoji_id, comment_id, user_id)
            return Response({"is_success": is_success, "new_emoji_count": new_emoji_count})
        except ValueError as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error adding emoji to comment: {e}")
            return Response({"error": "Failed to add emoji"}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=False, methods=['post'])
    def remove_emoji_by_thread_id(self, request):
        try:
            body = parse_json_body(request)
            thread_id = body.get('thread_id')
            emoji_id = body.get('emoji_id')

            if thread_id is None or emoji_id is None:
                return Response({"error": "Missing thread_id or emoji_id"}, status=status.HTTP_400_BAD_REQUEST)

            user_id = request.user.id
            is_success, new_emoji_count = redis_helpers.redis_remove_emoji_by_thread_and_user_id(emoji_id, thread_id, user_id)
            return Response({"is_success": is_success, "new_emoji_count": new_emoji_count})
        except ValueError as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error removing emoji from thread: {e}")
            return Response({"error": "Failed to remove emoji"}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=False, methods=['post'])
    def remove_emoji_by_comment_id(self, request):
        try:
            body = parse_json_body(request)
            comment_id = body.get('comment_id')
            emoji_id = body.get('emoji_id')

            if comment_id is None or emoji_id is None:
                return Response({"error": "Missing comment_id or emoji_id"}, status=status.HTTP_400_BAD_REQUEST)

            user_id = request.user.id
            is_success, new_emoji_count = redis_helpers.redis_remove_emoji_by_comment_and_user_id(emoji_id, comment_id, user_id)
            return Response({"is_success": is_success, "new_emoji_count": new_emoji_count})
        except ValueError as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error removing emoji from comment: {e}")
            return Response({"error": "Failed to remove emoji"}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


class ReportViewSet(viewsets.ModelViewSet):
    queryset = Report.objects.all()
    serializer_class = ReportSerializer
    permission_classes = [IsAuthenticated]

    @action(detail=False, methods=['post'])
    def add_report_by_thread_id(self, request, pk=None):
        try:
            body = parse_json_body(request)
            thread_id = body.get('thread_id')
            report_reason = body.get('report_reason')

            if thread_id is None or not report_reason:
                return Response({"error": "Missing thread_id or report_reason"}, status=status.HTTP_400_BAD_REQUEST)

            thread = Thread.objects.get(pk=thread_id)
            user = request.user
            new_report = Report.create(user, thread, None, report_reason)
            serializer = self.get_serializer(new_report, many=False)
            return Response(serializer.data)
        except Thread.DoesNotExist:
            return Response({"error": "Thread not found"}, status=status.HTTP_404_NOT_FOUND)
        except ValueError as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error creating report: {e}")
            return Response({"error": "Failed to create report"}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=False, methods=['post'])
    def add_report_by_comment_id(self, request, pk=None):
        try:
            body = parse_json_body(request)
            comment_id = body.get('comment_id')
            report_reason = body.get('report_reason')

            if comment_id is None or not report_reason:
                return Response({"error": "Missing comment_id or report_reason"}, status=status.HTTP_400_BAD_REQUEST)

            comment = Comment.objects.get(pk=comment_id)
            user = request.user
            new_report = Report.create(user, None, comment, report_reason)
            serializer = self.get_serializer(new_report, many=False)
            return Response(serializer.data)
        except Comment.DoesNotExist:
            return Response({"error": "Comment not found"}, status=status.HTTP_404_NOT_FOUND)
        except ValueError as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error creating report: {e}")
            return Response({"error": "Failed to create report"}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


class VoteViewSet(viewsets.ModelViewSet):
    queryset = Vote.objects.all()
    serializer_class = VoteSerializer
    permission_classes = [IsAuthenticated]

    @action(detail=False, methods=['post'])
    def add_new_upvote_by_comment_id(self, request, pk=None):
        try:
            body = parse_json_body(request)
            comment_id = body.get('comment_id')

            if comment_id is None:
                return Response({"error": "Missing comment_id"}, status=status.HTTP_400_BAD_REQUEST)

            comment = Comment.objects.get(pk=comment_id)
            user = request.user

            new_vote = Vote.create(user, 1, None, comment)
            updated_comment = comment.increment_upvotes()
            redis_helpers.redis_insert_comment_choose(updated_comment, False)
            redis_helpers.redis_insert_vote(new_vote, None, updated_comment.id)

            serializer = self.get_serializer(new_vote, many=False)
            return Response(serializer.data)
        except Comment.DoesNotExist:
            return Response({"error": "Comment not found"}, status=status.HTTP_404_NOT_FOUND)
        except ValueError as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error adding upvote: {e}")
            return Response({"error": "Failed to add upvote"}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=False, methods=['post'])
    def upvote_by_vote_id(self, request, pk=None):
        try:
            body = parse_json_body(request)
            vote_id = body.get('vote_id')

            if vote_id is None:
                return Response({"error": "Missing vote_id"}, status=status.HTTP_400_BAD_REQUEST)

            found_vote = Vote.objects.get(pk=vote_id)
            user_id = request.user.id

            if found_vote.comment is not None:
                comment = found_vote.comment
                updated_comment = comment.increment_upvotes()
                redis_helpers.redis_insert_comment_choose(updated_comment, False)
            else:
                thread = found_vote.thread
                updated_thread = thread.increment_upvotes()
                redis_helpers.redis_insert_thread(thread)

            found_vote.set_upvote()

            if found_vote.comment is not None:
                redis_helpers.redis_set_upvote(vote_id, None, found_vote.comment.id, user_id)
            else:
                redis_helpers.redis_set_upvote(vote_id, found_vote.thread.id, None, user_id)

            return Response(True)
        except Vote.DoesNotExist:
            return Response({"error": "Vote not found"}, status=status.HTTP_404_NOT_FOUND)
        except ValueError as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error processing upvote: {e}")
            return Response({"error": "Failed to process upvote"}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=False, methods=['post'])
    def downvote_to_upvote_by_comment_id(self, request, pk=None):
        try:
            body = parse_json_body(request)
            vote_id = body.get('vote_id')

            if vote_id is None:
                return Response({"error": "Missing vote_id"}, status=status.HTTP_400_BAD_REQUEST)

            user_id = request.user.id
            found_vote = Vote.objects.get(pk=vote_id)
            updated_comment = found_vote.switch_vote_comment()
            redis_helpers.redis_insert_comment_choose(updated_comment, False)
            redis_helpers.redis_flip_downvote_to_upvote(vote_id, None, updated_comment.id, user_id)

            serializer = self.get_serializer(found_vote, many=False)
            return Response(serializer.data)
        except Vote.DoesNotExist:
            return Response({"error": "Vote not found"}, status=status.HTTP_404_NOT_FOUND)
        except ValueError as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error switching vote: {e}")
            return Response({"error": "Failed to switch vote"}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=False, methods=['post'])
    def add_new_downvote_by_comment_id(self, request, pk=None):
        try:
            body = parse_json_body(request)
            comment_id = body.get('comment_id')

            if comment_id is None:
                return Response({"error": "Missing comment_id"}, status=status.HTTP_400_BAD_REQUEST)

            user_id = request.user.id
            comment = Comment.objects.get(pk=comment_id)
            user = request.user

            new_vote = Vote.create(user, -1, None, comment)
            updated_comment = comment.increment_downvotes()
            redis_helpers.redis_insert_comment_choose(updated_comment, False)
            redis_helpers.redis_insert_vote(new_vote, None, updated_comment.id)

            serializer = self.get_serializer(new_vote, many=False)
            return Response(serializer.data)
        except Comment.DoesNotExist:
            return Response({"error": "Comment not found"}, status=status.HTTP_404_NOT_FOUND)
        except ValueError as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error adding downvote: {e}")
            return Response({"error": "Failed to add downvote"}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=False, methods=['post'])
    def downvote_by_vote_id(self, request, pk=None):
        try:
            body = parse_json_body(request)
            vote_id = body.get('vote_id')

            if vote_id is None:
                return Response({"error": "Missing vote_id"}, status=status.HTTP_400_BAD_REQUEST)

            found_vote = Vote.objects.get(pk=vote_id)
            user_id = request.user.id

            if found_vote.comment is not None:
                comment = found_vote.comment
                updated_comment = comment.increment_downvotes()
                redis_helpers.redis_insert_comment_choose(updated_comment, False)
            else:
                thread = found_vote.thread
                updated_thread = thread.increment_downvotes()
                redis_helpers.redis_insert_thread(thread)

            found_vote.set_downvote()

            if found_vote.comment is not None:
                redis_helpers.redis_set_downvote(vote_id, None, found_vote.comment.id, user_id)
            else:
                redis_helpers.redis_set_downvote(vote_id, found_vote.thread.id, None, user_id)

            return Response(True)
        except Vote.DoesNotExist:
            return Response({"error": "Vote not found"}, status=status.HTTP_404_NOT_FOUND)
        except ValueError as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error processing downvote: {e}")
            return Response({"error": "Failed to process downvote"}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=False, methods=['post'])
    def upvote_to_downvote_by_comment_id(self, request, pk=None):
        try:
            body = parse_json_body(request)
            vote_id = body.get('vote_id')

            if vote_id is None:
                return Response({"error": "Missing vote_id"}, status=status.HTTP_400_BAD_REQUEST)

            user_id = request.user.id
            found_vote = Vote.objects.get(pk=vote_id)
            updated_comment = found_vote.switch_vote_comment()
            redis_helpers.redis_insert_comment_choose(updated_comment, False)
            redis_helpers.redis_flip_upvote_to_downvote(vote_id, None, updated_comment.id, user_id)

            serializer = self.get_serializer(found_vote, many=False)
            return Response(serializer.data)
        except Vote.DoesNotExist:
            return Response({"error": "Vote not found"}, status=status.HTTP_404_NOT_FOUND)
        except ValueError as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error switching vote: {e}")
            return Response({"error": "Failed to switch vote"}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=False, methods=['post'])
    def add_new_upvote_by_thread_id(self, request, pk=None):
        try:
            body = parse_json_body(request)
            thread_id = body.get('thread_id')

            if thread_id is None:
                return Response({"error": "Missing thread_id"}, status=status.HTTP_400_BAD_REQUEST)

            user_id = request.user.id
            thread = Thread.objects.get(pk=thread_id)
            user = request.user

            new_vote = Vote.create(user, 1, thread, None)
            updated_thread = thread.increment_upvotes()
            redis_helpers.redis_insert_thread(updated_thread)
            redis_helpers.redis_insert_vote(new_vote, updated_thread.id, None)

            serializer = self.get_serializer(new_vote, many=False)
            return Response(serializer.data)
        except Thread.DoesNotExist:
            return Response({"error": "Thread not found"}, status=status.HTTP_404_NOT_FOUND)
        except ValueError as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error adding upvote: {e}")
            return Response({"error": "Failed to add upvote"}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=False, methods=['post'])
    def downvote_to_upvote_by_thread_id(self, request, pk=None):
        try:
            body = parse_json_body(request)
            vote_id = body.get('vote_id')

            if vote_id is None:
                return Response({"error": "Missing vote_id"}, status=status.HTTP_400_BAD_REQUEST)

            user_id = request.user.id
            found_vote = Vote.objects.get(pk=vote_id)
            updated_thread = found_vote.switch_vote_thread()
            redis_helpers.redis_insert_thread(updated_thread)
            redis_helpers.redis_flip_downvote_to_upvote(vote_id, updated_thread.id, None, user_id)

            serializer = self.get_serializer(found_vote, many=False)
            return Response(serializer.data)
        except Vote.DoesNotExist:
            return Response({"error": "Vote not found"}, status=status.HTTP_404_NOT_FOUND)
        except ValueError as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error switching vote: {e}")
            return Response({"error": "Failed to switch vote"}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=False, methods=['post'])
    def add_new_downvote_by_thread_id(self, request, pk=None):
        try:
            body = parse_json_body(request)
            thread_id = body.get('thread_id')

            if thread_id is None:
                return Response({"error": "Missing thread_id"}, status=status.HTTP_400_BAD_REQUEST)

            user_id = request.user.id
            thread = Thread.objects.get(pk=thread_id)
            user = request.user

            new_vote = Vote.create(user, -1, thread, None)
            updated_thread = thread.increment_downvotes()
            redis_helpers.redis_insert_thread(updated_thread)
            redis_helpers.redis_insert_vote(new_vote, updated_thread.id, None)

            serializer = self.get_serializer(new_vote, many=False)
            return Response(serializer.data)
        except Thread.DoesNotExist:
            return Response({"error": "Thread not found"}, status=status.HTTP_404_NOT_FOUND)
        except ValueError as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error adding downvote: {e}")
            return Response({"error": "Failed to add downvote"}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=False, methods=['post'])
    def upvote_to_downvote_by_thread_id(self, request, pk=None):
        try:
            body = parse_json_body(request)
            vote_id = body.get('vote_id')

            if vote_id is None:
                return Response({"error": "Missing vote_id"}, status=status.HTTP_400_BAD_REQUEST)

            user_id = request.user.id
            found_vote = Vote.objects.get(pk=vote_id)
            updated_thread = found_vote.switch_vote_thread()
            redis_helpers.redis_insert_thread(updated_thread)
            redis_helpers.redis_flip_upvote_to_downvote(vote_id, updated_thread.id, None, user_id)

            serializer = self.get_serializer(found_vote, many=False)
            return Response(serializer.data)
        except Vote.DoesNotExist:
            return Response({"error": "Vote not found"}, status=status.HTTP_404_NOT_FOUND)
        except ValueError as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error switching vote: {e}")
            return Response({"error": "Failed to switch vote"}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=False, methods=['post'])
    def delete_vote_by_vote_id_thread(self, request, pk=None):
        try:
            body = parse_json_body(request)
            vote_id = body.get('vote_id')

            if vote_id is None:
                return Response({"error": "Missing vote_id"}, status=status.HTTP_400_BAD_REQUEST)

            user_id = request.user.id
            found_vote = Vote.objects.get(pk=vote_id)
            updated_thread = Vote.delete_thread_vote(vote_id)
            redis_helpers.redis_insert_thread(updated_thread)
            redis_helpers.redis_unvote(vote_id, updated_thread.id, None, user_id, found_vote.direction)

            serializer = ThreadSerializer(updated_thread, many=False)
            return Response(serializer.data)
        except Vote.DoesNotExist:
            return Response({"error": "Vote not found"}, status=status.HTTP_404_NOT_FOUND)
        except ValueError as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error deleting vote: {e}")
            return Response({"error": "Failed to delete vote"}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=False, methods=['post'])
    def delete_vote_by_vote_id_comment(self, request, pk=None):
        try:
            body = parse_json_body(request)
            vote_id = body.get('vote_id')

            if vote_id is None:
                return Response({"error": "Missing vote_id"}, status=status.HTTP_400_BAD_REQUEST)

            user_id = request.user.id
            found_vote = Vote.objects.get(pk=vote_id)
            updated_comment = Vote.delete_comment_vote(vote_id)
            redis_helpers.redis_insert_comment_choose(updated_comment, False)
            redis_helpers.redis_unvote(vote_id, None, updated_comment.id, user_id, found_vote.direction)

            serializer = CommentSerializer(updated_comment, many=False)
            return Response(serializer.data)
        except Vote.DoesNotExist:
            return Response({"error": "Vote not found"}, status=status.HTTP_404_NOT_FOUND)
        except ValueError as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error deleting vote: {e}")
            return Response({"error": "Failed to delete vote"}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


class CommentViewSet(viewsets.ModelViewSet):
    queryset = Comment.objects.all()
    serializer_class = CommentSerializer

    def get_permissions(self):
        if self.action in ['list', 'retrieve', 'get_comment_tree_by_thread_id', 'get_comment_tree_by_parent_comment']:
            return [AllowAny()]
        return [IsAuthenticated()]

    @action(detail=False, methods=['post'], permission_classes=[IsAuthenticated])
    def post_comment_by_thread_id(self, request, pk=None):
        try:
            thread_id = get_int_param(request, 'thread_id')
            parent_thread = Thread.objects.get(pk=thread_id)
            body = parse_json_body(request)

            content_string = body.get('content_string')
            content_attributes = body.get('content_attributes')

            if content_string is None:
                return Response({"error": "Missing content_string"}, status=status.HTTP_400_BAD_REQUEST)

            user = request.user
            new_comment = Comment.create(
                parent_thread=parent_thread,
                parent_post=None,
                content_string=content_string,
                content_attributes=content_attributes or {},
                author=user
            )
            new_vote = Vote.create(user, 1, None, new_comment)

            new_redis_comment = redis_helpers.redis_insert_comment(new_comment, thread_id, True)
            new_redis_vote = redis_helpers.redis_insert_vote(new_vote, None, new_comment.id)
            redis_user = redis_helpers.redis_get_user_by_id(user.id)

            new_redis_comment["votes"] = [new_redis_vote]
            new_redis_comment["users"] = [redis_user]
            new_redis_comment["has_next_page"] = False

            return Response({
                "comment_response": new_redis_comment,
                "vote_response": new_redis_vote,
                "user_response": redis_user
            })
        except Thread.DoesNotExist:
            return Response({"error": "Thread not found"}, status=status.HTTP_404_NOT_FOUND)
        except ValueError as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error creating comment: {e}")
            return Response({"error": "Failed to create comment"}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=False, methods=['post'], permission_classes=[IsAuthenticated])
    def post_comment_by_parent_comment_id(self, request, pk=None):
        try:
            parent_comment_id = get_int_param(request, 'parent_comment_id')
            parent_comment = Comment.objects.get(pk=parent_comment_id)
            body = parse_json_body(request)

            content_string = body.get('content_string')
            content_attributes = body.get('content_attributes')

            if content_string is None:
                return Response({"error": "Missing content_string"}, status=status.HTTP_400_BAD_REQUEST)

            user = request.user
            new_child_comment = Comment.create(
                parent_thread=None,
                parent_post=parent_comment,
                content_string=content_string,
                content_attributes=content_attributes or {},
                author=user
            )
            new_vote = Vote.create(user, 1, None, new_child_comment)

            new_redis_comment = redis_helpers.redis_insert_child_comment(new_child_comment, True)
            new_redis_vote = redis_helpers.redis_insert_vote(new_vote, None, new_child_comment.id)
            redis_user = redis_helpers.redis_get_user_by_id(user.id)

            new_redis_comment["votes"] = [new_redis_vote]
            new_redis_comment["users"] = [redis_user]
            new_redis_comment["has_next_page"] = False

            return Response({
                "comment_response": new_redis_comment,
                "vote_response": new_redis_vote,
                "user_response": redis_user
            })
        except Comment.DoesNotExist:
            return Response({"error": "Parent comment not found"}, status=status.HTTP_404_NOT_FOUND)
        except ValueError as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error creating reply: {e}")
            return Response({"error": "Failed to create reply"}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=False, methods=['get'])
    def get_comment_tree_by_parent_comment(self, request, pk=None):
        try:
            start = get_int_param(request, 'start')
            count = get_int_param(request, 'count')
            size = get_int_param(request, 'size')
            parent_comment_id = get_int_param(request, 'parent_comment_id')
            user_id = request.user.id if request.user.is_authenticated else None

            blacklisted_user_ids = []
            hidden_comment_ids = []

            if user_id:
                blacklisted_user_ids = redis_helpers.redis_get_blacklisted_user_ids_by_user_id(user_id)
                hidden_comment_ids = redis_helpers.redis_get_hidden_comment_ids_by_user_id(user_id)

            serialized_comments, comment_breaks_arr, has_next_page = \
                redis_helpers.redis_generate_tree_by_parent_comment_id(
                    parent_comment_id, size, count, start, user_id,
                    blacklisted_user_ids, hidden_comment_ids
                )

            return Response({
                "comments_response": serialized_comments,
                "comment_breaks_arr": comment_breaks_arr,
                "has_next_page": has_next_page
            })
        except ValueError as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching comment tree: {e}")
            return Response({"error": "Failed to fetch comments"}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=False, methods=['get'])
    def get_comment_tree_by_thread_id(self, request, pk=None):
        try:
            start = get_int_param(request, 'start')
            count = get_int_param(request, 'count')
            size = get_int_param(request, 'size')
            parent_thread_id = get_int_param(request, 'parent_thread_id')
            user_id = request.user.id if request.user.is_authenticated else None

            blacklisted_user_ids = []
            hidden_comment_ids = []

            if user_id:
                blacklisted_user_ids = redis_helpers.redis_get_blacklisted_user_ids_by_user_id(user_id)
                hidden_comment_ids = redis_helpers.redis_get_hidden_comment_ids_by_user_id(user_id)

            serialized_comments, comment_breaks_arr, has_next_page = \
                redis_helpers.redis_generate_tree_by_parent_thread_id(
                    parent_thread_id, size, count, start, user_id,
                    blacklisted_user_ids, hidden_comment_ids
                )

            return Response({
                "comments_response": serialized_comments,
                "comment_breaks_arr": comment_breaks_arr,
                "has_next_page": has_next_page
            })
        except ValueError as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching comment tree: {e}")
            return Response({"error": "Failed to fetch comments"}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


class UserViewSet(viewsets.ModelViewSet):
    queryset = User.objects.all()
    serializer_class = UserSerializer
    permission_classes = [AllowAny]

    def create(self, request, *args, **kwargs):
        try:
            serializer = self.get_serializer(data=request.data)
            serializer.is_valid(raise_exception=True)
            self.perform_create(serializer)

            new_user = User.objects.get(pk=serializer.data['id'])
            redis_helpers.redis_insert_user(new_user.userprofile)

            return Response(serializer.data, status=status.HTTP_201_CREATED)
        except Exception as e:
            logger.error(f"Error creating user: {e}")
            return Response({"error": "Failed to create user"}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


class UserProfileViewSet(viewsets.ModelViewSet):
    queryset = UserProfile.objects.all()
    serializer_class = UserProfileSerializer
    permission_classes = [IsAuthenticated]

    @action(detail=False, methods=['post'])
    def upload_profile_image(self, request, pk=None):
        try:
            user_id = request.user.id
            body = parse_json_body(request)

            profile_image_url = body.get("profile_image_url")
            profile_image_width = body.get("profile_image_width")
            profile_image_height = body.get("profile_image_height")

            if not profile_image_url:
                return Response({"error": "Missing profile_image_url"}, status=status.HTTP_400_BAD_REQUEST)

            user = UserProfile.objects.get(pk=user_id)
            user.profile_image_url = profile_image_url
            user.profile_image_width = profile_image_width or 0
            user.profile_image_height = profile_image_height or 0
            user.save()

            redis_helpers.redis_insert_user(user)
            return Response({"success": True})
        except UserProfile.DoesNotExist:
            return Response({"error": "User profile not found"}, status=status.HTTP_404_NOT_FOUND)
        except ValueError as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error uploading profile image: {e}")
            return Response({"error": "Failed to upload profile image"}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=False, methods=['get'])
    def get_blacklisted_user_ids_by_user_id(self, request, pk=None):
        try:
            user_id = request.user.id
            serialized_blacklisted_user_ids = redis_helpers.redis_get_blacklisted_user_ids_by_user_id(user_id)
            return Response({"blacklisted_user_ids": serialized_blacklisted_user_ids})
        except Exception as e:
            logger.error(f"Error fetching blacklisted users: {e}")
            return Response({"error": "Failed to fetch blacklisted users"}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=False, methods=['get'])
    def get_blacklisted_users_by_user_id(self, request, pk=None):
        try:
            user_id = request.user.id
            serialized_blacklisted_users = redis_helpers.redis_get_blacklisted_users_by_user_id(user_id)
            return Response({"blacklisted_users": serialized_blacklisted_users})
        except Exception as e:
            logger.error(f"Error fetching blacklisted users: {e}")
            return Response({"error": "Failed to fetch blacklisted users"}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=False, methods=['post'])
    def add_user_to_blacklist_by_user_id(self, request, pk=None):
        try:
            user_id = request.user.id
            body = parse_json_body(request)
            blacklisted_user_id = body.get('blacklist_user_id')

            if blacklisted_user_id is None:
                return Response({"error": "Missing blacklist_user_id"}, status=status.HTTP_400_BAD_REQUEST)

            user = User.objects.get(pk=user_id)
            blacklisted_user = User.objects.get(pk=blacklisted_user_id)

            user.userprofile.add_user_to_blacklist(blacklisted_user.userprofile)
            redis_helpers.redis_add_blacklisted_user_by_user_id(user.id, blacklisted_user.id)

            return Response({"success": True})
        except User.DoesNotExist:
            return Response({"error": "User not found"}, status=status.HTTP_404_NOT_FOUND)
        except ValueError as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error adding to blacklist: {e}")
            return Response({"error": "Failed to add user to blacklist"}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=False, methods=['post'])
    def remove_user_from_blacklist_by_user_id(self, request, pk=None):
        try:
            user_id = request.user.id
            body = parse_json_body(request)
            blacklisted_user_id = body.get('unblacklist_user_id')

            if blacklisted_user_id is None:
                return Response({"error": "Missing unblacklist_user_id"}, status=status.HTTP_400_BAD_REQUEST)

            user = User.objects.get(pk=user_id)
            blacklisted_user = User.objects.get(pk=blacklisted_user_id)

            user.userprofile.remove_user_from_blacklist(blacklisted_user.userprofile)
            redis_helpers.redis_remove_blacklisted_user_by_user_id(user.id, blacklisted_user.id)

            return Response({"success": True})
        except User.DoesNotExist:
            return Response({"error": "User not found"}, status=status.HTTP_404_NOT_FOUND)
        except ValueError as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error removing from blacklist: {e}")
            return Response({"error": "Failed to remove user from blacklist"}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=False, methods=['post'], permission_classes=[IsAdminUser])
    def ban_user_by_admin_user(self, request, pk=None):
        try:
            target_ban_user_id = get_int_param(request, 'banned_user_id')
            target_ban_user = User.objects.get(pk=target_ban_user_id)
            target_ban_user.userprofile.ban_user()
            return Response({"success": True})
        except User.DoesNotExist:
            return Response({"error": "User not found"}, status=status.HTTP_404_NOT_FOUND)
        except ValueError as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error banning user: {e}")
            return Response({"error": "Failed to ban user"}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=False, methods=['post'], permission_classes=[IsAdminUser])
    def unban_user_admin_user(self, request, pk=None):
        try:
            target_unban_user_id = get_int_param(request, 'unbanned_user_id')
            target_unban_user = User.objects.get(pk=target_unban_user_id)
            target_unban_user.userprofile.unban_user()
            return Response({"success": True})
        except User.DoesNotExist:
            return Response({"error": "User not found"}, status=status.HTTP_404_NOT_FOUND)
        except ValueError as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error unbanning user: {e}")
            return Response({"error": "Failed to unban user"}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=False, methods=['get'])
    def get_hidden_thread_ids_by_user_id(self, request, pk=None):
        try:
            user_id = request.user.id
            serialized_hidden_thread_ids = redis_helpers.redis_get_hidden_thread_ids_by_user_id(user_id)
            return Response({"hidden_thread_ids": serialized_hidden_thread_ids})
        except Exception as e:
            logger.error(f"Error fetching hidden threads: {e}")
            return Response({"error": "Failed to fetch hidden threads"}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=False, methods=['get'])
    def get_hidden_threads_by_user_id(self, request, pk=None):
        try:
            user_id = request.user.id
            serialized_hidden_threads = redis_helpers.redis_get_hidden_threads_by_user_id(user_id)
            return Response({"hidden_threads": serialized_hidden_threads})
        except Exception as e:
            logger.error(f"Error fetching hidden threads: {e}")
            return Response({"error": "Failed to fetch hidden threads"}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=False, methods=['post'])
    def hide_thread_by_user_id(self, request, pk=None):
        try:
            user_id = request.user.id
            user = User.objects.get(pk=user_id)
            body = parse_json_body(request)

            target_hide_thread_id = body.get('hide_thread_id')
            if target_hide_thread_id is None:
                return Response({"error": "Missing hide_thread_id"}, status=status.HTTP_400_BAD_REQUEST)

            target_hide_thread_id = int(target_hide_thread_id)
            target_hide_thread = Thread.objects.get(pk=target_hide_thread_id)

            user.userprofile.hide_thread(target_hide_thread)
            redis_helpers.redis_hide_thread_by_user_id(user_id, target_hide_thread_id)

            return Response({"success": True})
        except Thread.DoesNotExist:
            return Response({"error": "Thread not found"}, status=status.HTTP_404_NOT_FOUND)
        except ValueError as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error hiding thread: {e}")
            return Response({"error": "Failed to hide thread"}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=False, methods=['post'])
    def unhide_thread_by_user_id(self, request, pk=None):
        try:
            user_id = request.user.id
            user = User.objects.get(pk=user_id)
            body = parse_json_body(request)

            target_unhide_thread_id = body.get('unhide_thread_id')
            if target_unhide_thread_id is None:
                return Response({"error": "Missing unhide_thread_id"}, status=status.HTTP_400_BAD_REQUEST)

            target_unhide_thread_id = int(target_unhide_thread_id)
            target_unhide_thread = Thread.objects.get(pk=target_unhide_thread_id)

            user.userprofile.unhide_thread(target_unhide_thread)
            redis_helpers.redis_unhide_thread_by_user_id(user_id, target_unhide_thread_id)

            return Response({"success": True})
        except Thread.DoesNotExist:
            return Response({"error": "Thread not found"}, status=status.HTTP_404_NOT_FOUND)
        except ValueError as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error unhiding thread: {e}")
            return Response({"error": "Failed to unhide thread"}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=False, methods=['get'])
    def get_hidden_comment_ids_by_user_id(self, request, pk=None):
        try:
            user_id = request.user.id
            serialized_hidden_comment_ids = redis_helpers.redis_get_hidden_comment_ids_by_user_id(user_id)
            return Response({"hidden_comment_ids": serialized_hidden_comment_ids})
        except Exception as e:
            logger.error(f"Error fetching hidden comments: {e}")
            return Response({"error": "Failed to fetch hidden comments"}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=False, methods=['get'])
    def get_hidden_comments_by_user_id(self, request, pk=None):
        try:
            user_id = request.user.id
            serialized_hidden_comments = redis_helpers.redis_get_hidden_comments_by_user_id(user_id)
            return Response({"hidden_comments": serialized_hidden_comments})
        except Exception as e:
            logger.error(f"Error fetching hidden comments: {e}")
            return Response({"error": "Failed to fetch hidden comments"}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=False, methods=['post'])
    def hide_comment_by_user_id(self, request, pk=None):
        try:
            user_id = request.user.id
            user = User.objects.get(pk=user_id)
            body = parse_json_body(request)

            target_hide_comment_id = body.get('hide_comment_id')
            if target_hide_comment_id is None:
                return Response({"error": "Missing hide_comment_id"}, status=status.HTTP_400_BAD_REQUEST)

            target_hide_comment_id = int(target_hide_comment_id)
            target_hide_comment = Comment.objects.get(pk=target_hide_comment_id)

            user.userprofile.hide_comment(target_hide_comment)
            redis_helpers.redis_hide_comment_by_user_id(user_id, target_hide_comment_id)

            return Response({"success": True})
        except Comment.DoesNotExist:
            return Response({"error": "Comment not found"}, status=status.HTTP_404_NOT_FOUND)
        except ValueError as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error hiding comment: {e}")
            return Response({"error": "Failed to hide comment"}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=False, methods=['post'])
    def unhide_comment_by_user_id(self, request, pk=None):
        try:
            user_id = request.user.id
            user = User.objects.get(pk=user_id)
            body = parse_json_body(request)

            target_unhide_comment_id = body.get('unhide_comment_id')
            if target_unhide_comment_id is None:
                return Response({"error": "Missing unhide_comment_id"}, status=status.HTTP_400_BAD_REQUEST)

            target_unhide_comment_id = int(target_unhide_comment_id)
            target_unhide_comment = Comment.objects.get(pk=target_unhide_comment_id)

            user.userprofile.unhide_comment(target_unhide_comment)
            redis_helpers.redis_unhide_comment_by_user_id(user_id, target_unhide_comment_id)

            return Response({"success": True})
        except Comment.DoesNotExist:
            return Response({"error": "Comment not found"}, status=status.HTTP_404_NOT_FOUND)
        except ValueError as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error unhiding comment: {e}")
            return Response({"error": "Failed to unhide comment"}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


class GroupViewSet(viewsets.ModelViewSet):
    queryset = Group.objects.all()
    serializer_class = GroupSerializer
    permission_classes = [IsAdminUser]


class RedisServices(viewsets.GenericViewSet):
    queryset = Game.objects.none()
    permission_classes = [IsAdminUser]

    @action(detail=False, methods=['get'])
    def populate_games(self, request, pk=None):
        try:
            import os
            script_dir = os.path.dirname(__file__)
            rel_path = "../game_data.json"
            abs_file_path = os.path.join(script_dir, rel_path)

            with open(abs_file_path) as f:
                data = json.load(f)

            seen_developers = {}
            seen_genres = {}

            for game in data["games"]:
                try:
                    Game.objects.get(name=game["name"])
                    continue
                except Game.DoesNotExist:
                    pass

                if game["developer"] not in seen_developers:
                    developer, _ = Developer.objects.get_or_create(name=game["developer"])
                    seen_developers[game["developer"]] = developer
                else:
                    developer = seen_developers[game["developer"]]

                if game["genre"] not in seen_genres:
                    genre, _ = Genre.objects.get_or_create(name=game["genre"], defaults={"long_name": ""})
                    seen_genres[game["genre"]] = genre
                else:
                    genre = seen_genres[game["genre"]]

                date = datetime.datetime.strptime(game["release_date"], "%Y-%m-%d")
                last_updated_date = datetime.datetime.now()
                Game.objects.create(
                    name=game["name"],
                    release_date=date.date(),
                    developer=developer,
                    genre=genre,
                    last_updated=last_updated_date,
                    icon=game["icon"],
                    banner=game["banner"],
                    game_summary=game["game_summary"]
                )

            return Response({"success": True})
        except FileNotFoundError:
            return Response({"error": "Game data file not found"}, status=status.HTTP_404_NOT_FOUND)
        except json.JSONDecodeError:
            return Response({"error": "Invalid game data format"}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error populating games: {e}")
            return Response({"error": "Failed to populate games"}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=False, methods=['get'])
    def migrate_to_redis(self, request, pk=None):
        try:
            games = Game.objects.all()
            threads = Thread.objects.all()
            comments = Comment.objects.all()
            votes = Vote.objects.all()
            users = UserProfile.objects.all()

            redis_helpers.flush_redis()
            redis_helpers.redis_insert_games_bulk(games)
            redis_helpers.redis_insert_threads_bulk(threads)
            redis_helpers.redis_insert_comments_bulk(comments)
            redis_helpers.redis_insert_users_bulk(users)
            redis_helpers.redis_insert_votes_bulk(votes)

            users = User.objects.all()
            for user in users:
                followed_games = user.userprofile.find_followed_games()
                for game in followed_games.all():
                    redis_helpers.redis_follow_game(user, game)

            conn = get_redis_connection('default')
            res = []
            for thread in threads:
                response = conn.hgetall("thread:" + str(thread.id))
                res.append(redis_helpers.redis_thread_serializer(response))

            serialized_votes = VoteSerializer(votes, many=True)
            return Response(serialized_votes.data)
        except Exception as e:
            logger.error(f"Error migrating to Redis: {e}")
            return Response({"error": "Failed to migrate data to Redis"}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

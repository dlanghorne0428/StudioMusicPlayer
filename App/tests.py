from django.test import TestCase
from django.urls import reverse

from App.models.playlist import Playlist
from App.models.song import DANCE_TYPE_DEFAULT_PLAYLIST_COUNTS, Song
from App.models.user import User


class RandomPlaylistTests(TestCase):
    '''the random playlist form must not allow more songs than there are in the database'''

    def setUp(self):
        teacher = User.objects.create_user('teacher', password='pw', is_teacher=True)
        self.client.force_login(teacher)
        self.playlist = Playlist.objects.create(owner=teacher, title='Test')
        self.url = reverse('App:build_random_playlist', args=[self.playlist.id])
        for dance_type in ['Cha'] * 3 + ['Waltz'] * 5:
            Song.objects.create(dance_type=dance_type)
        # these cannot be picked for a local playlist
        Song.objects.create(title='{Placeholder} Cha', dance_type='Cha')
        Song.objects.create(title='Streaming', dance_type='Cha', spotify_track_id='abc')

    def form_data(self, total, **counts):
        data = {'%s_songs' % key: counts.get(key, 0) for key in DANCE_TYPE_DEFAULT_PLAYLIST_COUNTS}
        return dict(data, number_of_songs=total, prevent_back_to_back_styles='on')

    def test_form_is_limited_to_the_songs_in_the_database(self):
        fields = self.client.get(self.url).context['form'].fields
        # the defaults are 4 for Cha and 3 for Waltz
        self.assertEqual((fields['Cha_songs'].max_value, fields['Cha_songs'].initial), (3, 3))
        self.assertEqual((fields['Waltz_songs'].max_value, fields['Waltz_songs'].initial), (5, 3))
        self.assertEqual((fields['Rumba_songs'].max_value, fields['Rumba_songs'].initial), (0, 0))
        # the page wants the values to add up to the total
        self.assertEqual(fields['number_of_songs'].initial, 6)

    def test_streaming_playlist_is_limited_to_the_streaming_songs(self):
        Playlist.objects.update(streaming=True)
        fields = self.client.get(self.url).context['form'].fields
        self.assertEqual((fields['Cha_songs'].max_value, fields['Waltz_songs'].max_value), (1, 0))

    def test_too_many_songs_show_the_form_with_an_error(self):
        response = self.client.post(self.url, self.form_data(5, Cha=4, Waltz=1))
        self.assertEqual(response.status_code, 200)
        self.assertIn('Cha_songs', response.context['form'].errors)
        self.assertEqual(self.playlist.songs.count(), 0)

    def test_all_songs_can_be_used(self):
        data = self.form_data(8, Cha=3, Waltz=5)
        self.assertRedirects(self.client.post(self.url, data), reverse('App:edit_playlist', args=[self.playlist.id]))
        self.assertEqual(self.playlist.songs.count(), 8)

    def test_playlist_is_complete_if_only_one_style_is_left(self):
        self.client.post(self.url, self.form_data(5, Waltz=5))
        self.assertEqual(self.playlist.songs.count(), 5)

    def test_playlist_is_complete_with_other_styles_in_between(self):
        for dance_type in DANCE_TYPE_DEFAULT_PLAYLIST_COUNTS:
            Song.objects.create(dance_type=dance_type)
        self.client.post(self.url, self.form_data(5, Waltz=5))
        self.assertEqual(self.playlist.songs.count(), 5)

    def test_total_is_higher_than_the_number_of_songs(self):
        self.client.post(self.url, self.form_data(9, Cha=3, Waltz=5))
        self.assertEqual(self.playlist.songs.count(), 8)

    def test_browser_does_not_check_the_form_on_cancel(self):
        # without songs, the total is below its minimum
        Song.objects.all().delete()
        self.assertContains(self.client.get(self.url), '<input type="submit" name="cancel" value="Cancel" '
                            'class="btn btn-primary" id="submit-id-cancel" formnovalidate>', html=True)

    def test_user_preferences_are_not_limited(self):
        fields = self.client.get(reverse('App:user_preferences')).context['form'].fields
        self.assertEqual((fields['Cha_songs'].max_value, fields['Cha_songs'].initial), (100, 4))
        self.assertEqual(fields['number_of_songs'].initial, 50)

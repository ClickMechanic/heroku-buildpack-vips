/* Probe the libvips SVG header sniffer through every loader entry point
 * that calls it. A non-image must be rejected without the process dying
 * on a signal. The vendored 8.12.1 archives fail that: vips_utf8_strcasestr
 * keeps reading after g_utf8_find_next_char returns NULL.
 *
 * Exit status:
 *   0  the bytes were rejected (NULL image or a negative thumbnail return)
 *   1  the bytes were accepted as an image
 *   2  the probe itself was invoked incorrectly
 * A signal (for example 139) means the sniffer dereferenced a null pointer.
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include <vips/vips.h>

static unsigned char *
read_file(const char *path, size_t *len)
{
	FILE *file;
	long size;
	unsigned char *buf;

	file = fopen(path, "rb");
	if (!file) {
		perror(path);
		exit(2);
	}
	if (fseek(file, 0, SEEK_END) != 0) {
		perror(path);
		exit(2);
	}
	size = ftell(file);
	if (size < 0) {
		perror(path);
		exit(2);
	}
	if (fseek(file, 0, SEEK_SET) != 0) {
		perror(path);
		exit(2);
	}
	buf = malloc(size ? (size_t) size : 1);
	if (!buf) {
		fprintf(stderr, "out of memory\n");
		exit(2);
	}
	if (fread(buf, 1, (size_t) size, file) != (size_t) size) {
		fprintf(stderr, "short read of %s\n", path);
		exit(2);
	}
	fclose(file);
	*len = (size_t) size;
	return buf;
}

int
main(int argc, char **argv)
{
	const char *mode;
	const char *path;
	unsigned char *buf = NULL;
	size_t len = 0;
	int rejected = 0;

	if (argc != 3) {
		fprintf(stderr,
			"usage: %s <buffer|thumbnail-buffer|source|thumbnail-source|file> <path>\n",
			argv[0]);
		return 2;
	}
	mode = argv[1];
	path = argv[2];

	if (VIPS_INIT(argv[0]))
		vips_error_exit(NULL);

	if (strcmp(mode, "file") != 0)
		buf = read_file(path, &len);

	if (strcmp(mode, "buffer") == 0) {
		VipsImage *image = vips_image_new_from_buffer(buf, len, "", NULL);

		if (!image)
			rejected = 1;
		else
			g_object_unref(image);
	}
	else if (strcmp(mode, "thumbnail-buffer") == 0) {
		VipsImage *image = NULL;

		if (vips_thumbnail_buffer(buf, len, &image, 16, NULL))
			rejected = 1;
		else if (image)
			g_object_unref(image);
	}
	else if (strcmp(mode, "source") == 0) {
		VipsSource *source = vips_source_new_from_memory(buf, len);
		VipsImage *image = vips_image_new_from_source(source, "", NULL);

		if (!image)
			rejected = 1;
		else
			g_object_unref(image);
		g_object_unref(source);
	}
	else if (strcmp(mode, "thumbnail-source") == 0) {
		VipsSource *source = vips_source_new_from_memory(buf, len);
		VipsImage *image = NULL;

		if (vips_thumbnail_source(source, &image, 16, NULL))
			rejected = 1;
		else if (image)
			g_object_unref(image);
		g_object_unref(source);
	}
	else if (strcmp(mode, "file") == 0) {
		VipsImage *image = vips_image_new_from_file(path, NULL);

		if (!image)
			rejected = 1;
		else
			g_object_unref(image);
	}
	else {
		fprintf(stderr, "unknown mode %s\n", mode);
		return 2;
	}

	free(buf);
	vips_shutdown();
	return rejected ? 0 : 1;
}

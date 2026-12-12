/*
 * Open a HEIC the way an application using this buildpack does: libvips'
 * heifload calls heif_context_read_* and then heif_decode_image. That decode
 * copies hvcC NAL units into libde265 (heif_decoder_libde265.cc). A safe
 * decoder returns, with or without an image. A crash or an AddressSanitizer
 * report means the HRD count wrote past the sequence-parameter object.
 */
#include <stdio.h>
#include <stdlib.h>
#include <libheif/heif.h>

static unsigned char *read_all(const char *path, size_t *out_len)
{
  FILE *fp = fopen(path, "rb");
  unsigned char *buf;
  long len;

  if (!fp) {
    perror(path);
    return NULL;
  }
  if (fseek(fp, 0, SEEK_END) != 0) {
    fclose(fp);
    return NULL;
  }
  len = ftell(fp);
  if (len < 0) {
    fclose(fp);
    return NULL;
  }
  if (fseek(fp, 0, SEEK_SET) != 0) {
    fclose(fp);
    return NULL;
  }
  buf = malloc((size_t) len);
  if (!buf) {
    fclose(fp);
    return NULL;
  }
  if (fread(buf, 1, (size_t) len, fp) != (size_t) len) {
    free(buf);
    fclose(fp);
    return NULL;
  }
  fclose(fp);
  *out_len = (size_t) len;
  return buf;
}

int main(int argc, char **argv)
{
  size_t len = 0;
  unsigned char *data;
  struct heif_context *ctx;
  struct heif_image_handle *handle = NULL;
  struct heif_image *img = NULL;
  struct heif_error err;

  if (argc != 2) {
    fprintf(stderr, "usage: %s <file.heic>\n", argv[0]);
    return 2;
  }
  if (!heif_have_decoder_for_format(heif_compression_HEVC)) {
    fprintf(stderr, "libheif has no HEVC decoder; the libde265 path was not built\n");
    return 2;
  }

  data = read_all(argv[1], &len);
  if (!data) {
    fprintf(stderr, "could not read %s\n", argv[1]);
    return 2;
  }

  ctx = heif_context_alloc();
  err = heif_context_read_from_memory(ctx, data, len, NULL);
  if (err.code != heif_error_Ok) {
    fprintf(stderr, "HEIC container was rejected before decode: %s\n",
            err.message ? err.message : "");
    heif_context_free(ctx);
    free(data);
    return 2;
  }

  err = heif_context_get_primary_image_handle(ctx, &handle);
  if (err.code != heif_error_Ok) {
    fprintf(stderr, "no primary image: %s\n", err.message ? err.message : "");
    heif_context_free(ctx);
    free(data);
    return 2;
  }

  /*
   * Undefined colorspace matches "decode what the bitstream contains". A
   * truncated file has no slice, so a fixed decoder returns an error here.
   * The failure this test cares about is dying inside the call.
   */
  err = heif_decode_image(handle, &img, heif_colorspace_undefined,
                          heif_chroma_undefined, NULL);
  if (err.code != heif_error_Ok) {
    fprintf(stderr, "decode returned an error without crashing: %s\n",
            err.message ? err.message : "");
  } else {
    fprintf(stderr, "decode produced an image without crashing\n");
  }

  if (img)
    heif_image_release(img);
  heif_image_handle_release(handle);
  heif_context_free(ctx);
  free(data);
  return 0;
}
